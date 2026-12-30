"""Switching: which failures move a call to the backup, and when a failing model is skipped and tried again."""

import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from conftest import code, serve
from test_limits import spent

from signalbox import fake_provider, providers
from signalbox.admin import CommandError
from signalbox.app import create_app

fake = fake_provider.app.state


@pytest.fixture(autouse=True)
def fresh_models(counters, signalbox_url):
    """Every test starts with all models working and nothing remembered about them."""
    def reset():
        fake.down.clear()
        for key in counters.scan_iter("signalbox:model:*"):
            counters.delete(key)
    reset()
    yield
    reset()


def fail_five_times(app, model="fake/ok"):
    fake.down.add(model)
    return [app.ask(model=model) for _ in range(5)]


def end_the_wait(counters, model="fake/ok"):
    """Move the clock on 30 seconds, by moving the saved time back."""
    key = f"signalbox:model:{model}:skip"
    assert 0 < int(counters.hget(key, "until")) - time.time() * 1000 <= 30_000
    counters.hset(key, "until", 1)


@pytest.mark.parametrize("model,reason", [
    ("slow", "timeout"), ("rate-limited", "rate_limited"), ("broken", "provider_error"),
    ("retired", "model_gone"), ("nonsense", "bad_reply")])
def test_these_failures_switch_to_the_backup(new_app, model, reason):
    app = new_app().spare()
    r = app.ask(model=f"fake/{model}")
    assert r.status_code == 200 and r.json()["model"] == "fake/backup"
    row, = app.records()
    assert (row["status"], row["model"], row["switched"]) == ("ok", "fake/backup", True)
    assert (row["switched_from"], row["switch_reason"]) == (f"fake/{model}", reason)


@pytest.mark.parametrize("model,kind", [("echo-error", "bad_request"), ("bad-key", "key_rejected")])
def test_these_failures_never_switch(new_app, model, kind):
    app, before = new_app().spare(), fake.by_model["fake/backup"]
    assert code(app.ask(model=f"fake/{model}")) == kind
    assert fake.by_model["fake/backup"] == before
    assert app.records()[0]["switched"] is False


def test_a_working_model_is_not_switched(new_app):
    app = new_app().spare()
    assert app.ask().json()["model"] == "fake/ok"
    assert (app.records()[0]["switched"], app.records()[0]["switched_from"]) == (False, None)


def test_an_app_without_a_backup_never_switches(new_app):
    app, before = new_app(), fake.by_model["fake/backup"]
    assert app.ask(model="fake/broken").status_code == 502
    assert fake.by_model["fake/backup"] == before


def test_the_backup_is_tried_once(new_app):
    app, before = new_app().spare("fake/broken"), fake.calls
    r = app.ask(model="fake/rate-limited")
    assert (r.status_code, code(r)) == (502, "provider_error") and fake.calls == before + 2
    row, = app.records()
    assert (row["status"], row["switched_from"]) == ("provider_error", "fake/rate-limited")


def test_both_tries_fit_in_the_time_allowed(new_app):
    app = new_app().spare("fake/slow")
    fake.down.clear()
    start = time.perf_counter()
    r = app.ask(model="fake/slow")  # its own backup, so it is tried once
    assert code(r) == "timeout" and time.perf_counter() - start < 1.4
    app.spare("fake/slow")
    start = time.perf_counter()
    assert code(app.ask(model="fake/nonsense")) == "timeout"  # the backup may use what the main model left
    assert 0.8 < time.perf_counter() - start < 1.4


def test_a_switched_call_counts_as_one_request_and_only_real_tokens(new_app, counters):
    app = new_app(requests_per_day=2, requests_per_minute=2).spare()
    assert [app.ask(model="fake/broken").status_code for _ in range(3)] == [200, 200, 429]
    assert spent(counters, app, "requests") == 2
    assert spent(counters, app, "tokens") == 300 and spent(counters, app, "cost") == 400


def test_the_backup_cannot_pass_the_token_limit(new_app):
    # The timed out call stays counted at 425 tokens, so 425 more don't fit
    app, before = new_app(tokens_per_day=800).spare(), fake.by_model["fake/backup"]
    assert code(app.ask(model="fake/slow", max_tokens=100)) == "timeout"
    assert fake.by_model["fake/backup"] == before


def test_five_failures_skip_the_model_for_every_app(new_app):
    one, two = new_app().spare(), new_app().spare()
    before = fake.by_model["fake/ok"]
    assert [r.status_code for r in fail_five_times(one)] == [200] * 5
    assert fake.by_model["fake/ok"] == before + 5
    assert one.ask().status_code == 200 and two.ask().status_code == 200
    assert fake.by_model["fake/ok"] == before + 5  # not contacted again
    row, = two.records()
    assert (row["switched_from"], row["switch_reason"]) == ("fake/ok", "provider_error")


def test_four_failures_do_not_skip_it(new_app):
    app = new_app().spare()
    fake.down.add("fake/ok")
    for _ in range(4):
        app.ask()
    fake.down.clear()
    assert app.ask().json()["model"] == "fake/ok"


def test_failures_older_than_a_minute_do_not_count(new_app, counters):
    app = new_app().spare()
    fake.down.add("fake/ok")
    for _ in range(4):
        app.ask()
    key = "signalbox:model:fake/ok:failures"
    for member, score in counters.zrange(key, 0, -1, withscores=True):
        counters.zadd(key, {member: score - 60_000})
    app.ask()
    fake.down.clear()
    assert app.ask().json()["model"] == "fake/ok"


def test_bad_requests_do_not_count_as_failures(new_app):
    app = new_app().spare()
    before = fake.by_model["fake/echo-error"]
    for _ in range(6):
        app.ask(model="fake/echo-error")
    assert fake.by_model["fake/echo-error"] == before + 6


def test_after_the_wait_exactly_one_call_tests_the_model(new_app, counters):
    app, before = new_app(requests_per_minute=100).spare(), fake.by_model["fake/slow"]

    def ask_together(calls):  # the test call is slow, so the others arrive while it is still running
        with ThreadPoolExecutor(calls) as pool:
            return [f.result().status_code for f in [pool.submit(app.ask, model="fake/slow") for _ in range(calls)]]
    assert ask_together(5) == [200] * 5
    end_the_wait(counters, "fake/slow")
    assert ask_together(10) == [200] * 10
    assert fake.by_model["fake/slow"] == before + 5 + 1
    end_the_wait(counters, "fake/slow")  # the failed test started a new wait


def test_a_successful_test_brings_the_model_back(new_app, counters):
    app = new_app().spare()
    fail_five_times(app)
    fake.down.clear()
    assert app.ask().json()["model"] == "fake/backup"
    end_the_wait(counters)
    assert [app.ask().json()["model"] for _ in range(2)] == ["fake/ok"] * 2


def test_a_skipped_model_is_still_tried_for_an_app_without_a_backup(new_app):
    app = new_app()
    fail_five_times(app)
    fake.down.clear()
    assert app.ask().json()["model"] == "fake/ok"


def test_when_both_models_are_skipped_the_main_one_is_still_tried(new_app):
    app = new_app().spare()
    fake.down.add("fake/backup")
    assert [r.status_code for r in fail_five_times(app)] == [502] * 5
    fake.down.clear()
    assert app.ask().json()["model"] == "fake/ok"


def test_every_server_agrees_on_what_is_skipped(new_app, make_settings):
    app = new_app().spare()
    fail_five_times(app)
    before = fake.by_model["fake/ok"]
    with serve(create_app(make_settings())) as other:
        assert app.ask(url=other).status_code == 200
    assert fake.by_model["fake/ok"] == before


def test_what_is_remembered_about_models_expires(new_app, counters):
    fail_five_times(new_app().spare())
    new_app().ask(model="fake/broken")
    keys = list(counters.scan_iter("signalbox:model:*"))
    assert len(keys) >= 2 and all(0 < counters.ttl(k) <= 600 for k in keys)


def test_a_backup_must_be_a_known_model(cli, new_app):
    app = new_app()
    for bad in ("unknown/model", ""):
        with pytest.raises(CommandError):
            cli("set-backup", app.name, bad)


def test_a_backup_can_be_removed(cli, new_app):
    app = new_app().spare()
    cli("set-backup", app.name, "none")
    assert app.ask(model="fake/broken").status_code == 502


def test_a_backup_is_not_open_to_direct_calls(new_app):
    assert code(new_app().spare().ask(model="fake/backup")) == "model_not_allowed"


def test_models_can_be_replaced(cli, new_app):
    app = new_app()
    cli("set-models", app.name, "--model=fake/backup")
    assert app.ask(model="fake/backup").status_code == 200 and code(app.ask()) == "model_not_allowed"
    with pytest.raises(CommandError):
        cli("set-models", app.name, "--model=unknown/model")


@pytest.mark.parametrize("model,said", [("fake/ok", "answered"), ("fake/retired", "model_decommissioned"),
                                        ("fake/echo-error", "invalid")])
def test_check_model_shows_the_error_code(cli, model, said):
    shown = cli("check-model", model)
    assert said in shown and "Could not process" not in shown


def test_an_error_code_that_could_hold_text_is_dropped():
    assert providers._code({"error": {"code": "model_not_found"}}) == "model_not_found"
    for code_ in ("call 9876501234", "Zebediah", {"a": 1}, None, "a" * 61):
        assert providers._code({"error": {"code": code_}}) is None


def test_dashboard_says_when_the_backup_is_answering(owner, new_app):
    app = new_app().spare()

    def shown():
        return next(a for a in owner.get("/api/apps").json()["apps"] if a["name"] == app.name)
    assert shown()["backup_model"] == "fake/backup" and shown()["on_backup"] is None
    app.ask(model="fake/retired")
    assert {**shown()["on_backup"], "at": 0} == {"main": "fake/retired", "reason": "model_gone", "at": 0}
    assert owner.get(f"/api/apps/{app.name}/usage").json()["switch_reasons"] == [{"status": "model_gone", "calls": 1}]
    call, = owner.get(f"/api/apps/{app.name}/calls").json()["calls"]
    assert (call["switched_from"], call["switch_reason"]) == ("fake/retired", "model_gone")
    app.ask()
    assert shown()["on_backup"] is None

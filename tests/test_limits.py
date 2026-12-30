"""Limits hold when many calls arrive together, and calls are refused when they can't be checked."""

import time
from concurrent.futures import ThreadPoolExecutor

from conftest import code, serve

from signalbox import fake_provider
from signalbox.app import create_app


def spent(counters, app, what):
    day = time.strftime("%Y%m%d", time.gmtime())
    return int(counters.get(f"signalbox:{app.id}:{day}:{what}") or 0)


def test_twenty_calls_at_once_cannot_pass_a_limit_of_ten(new_app):
    app = new_app(requests_per_minute=10)
    with ThreadPoolExecutor(20) as pool:
        answers = [f.result() for f in [pool.submit(app.ask) for _ in range(20)]]
    assert sorted(a.status_code for a in answers) == [200] * 10 + [429] * 10
    refused = next(a for a in answers if a.status_code == 429)
    assert code(refused) == "limit_reached" and 1 <= int(refused.headers["retry-after"]) <= 60


def test_token_limit_holds_for_calls_at_once(new_app):
    # Each call may use up to 325 + 100 tokens, so only two fit in 1,000 while they are all running
    app = new_app(tokens_per_day=1000)
    with ThreadPoolExecutor(6) as pool:
        answers = [f.result() for f in [pool.submit(app.ask, model="fake/slow", max_tokens=100) for _ in range(6)]]
    assert sorted(a.status_code for a in answers) == [429] * 4 + [504] * 2


def test_real_use_replaces_the_reserved_amount(new_app, counters):
    app = new_app()
    app.ask(max_tokens=4000)
    assert spent(counters, app, "tokens") == 150 and spent(counters, app, "cost") == 200


def test_a_failed_call_costs_nothing_but_a_timeout_stays_counted(new_app, counters):
    failed, timed_out = new_app(), new_app()
    failed.ask(model="fake/broken")
    timed_out.ask(model="fake/slow", max_tokens=100)
    assert spent(counters, failed, "tokens") == 0 and spent(counters, failed, "requests") == 1
    assert spent(counters, timed_out, "tokens") == 425  # the provider may have done the work


def test_cost_limit(new_app):
    app = new_app(cost_per_day_usd="0.0006")  # 600 millionths of a dollar; a call reserves 325 + 2 x 100
    assert [app.ask(max_tokens=100).status_code for _ in range(2)] == [200, 429]


def test_max_tokens_is_capped(new_app, counters):
    app = new_app()
    app.ask(model="fake/slow", max_tokens=1_000_000)
    assert spent(counters, app, "tokens") == 325 + 4096


def test_a_refused_call_is_recorded_and_never_sent(new_app):
    app = new_app(requests_per_day=1)
    app.ask()
    before = fake_provider.app.state.calls
    assert app.ask().status_code == 429
    assert fake_provider.app.state.calls == before
    assert [r["status"] for r in app.records()] == ["ok", "limit_reached"]


def test_redis_down_refuses_the_call(new_app, make_settings):
    app, before = new_app(), fake_provider.app.state.calls
    with serve(create_app(make_settings(redis_url="redis://127.0.0.1:1"))) as url:
        r = app.ask(url=url)
    assert (r.status_code, code(r)) == (503, "limits_unavailable")
    assert fake_provider.app.state.calls == before


def test_postgresql_down_refuses_the_call(new_app, make_settings):
    app, before = new_app(), fake_provider.app.state.calls
    with serve(create_app(make_settings(database_url="postgresql://x:y@127.0.0.1:1/test"))) as url:
        r = app.ask(url=url)
    assert (r.status_code, code(r)) == (503, "keys_unavailable")
    assert fake_provider.app.state.calls == before


def test_counters_expire(new_app, counters):
    app = new_app()
    app.ask()
    keys = list(counters.scan_iter(f"signalbox:{app.id}:*"))
    assert len(keys) == 4 and all(0 < counters.ttl(k) <= 172800 for k in keys)

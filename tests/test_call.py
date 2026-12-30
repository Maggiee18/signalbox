"""The call: what may be sent, how failures are reported, and what is recorded."""

from decimal import Decimal

import httpx
import pytest
from conftest import code, serve

from signalbox import fake_provider, records
from signalbox.app import create_app


def test_reply_and_record(new_app):
    app = new_app()
    r = app.ask(temperature=0, max_tokens=700, reasoning_effort="low")
    assert r.json()["choices"][0]["message"]["content"] == fake_provider.REPLY
    row = app.records()[0]
    assert (row["model"], row["status"], row["http_status"], row["switched"]) == ("fake/ok", "ok", 200, False)
    assert (row["prompt_tokens"], row["completion_tokens"]) == (100, 50)
    assert row["cost_usd"] == Decimal("0.000200")  # 100 tokens at $1 a million, 50 at $2 a million
    assert 0 <= row["provider_ms"] <= row["total_ms"]


@pytest.mark.parametrize("model,status,kind", [
    ("slow", 504, "timeout"), ("rate-limited", 429, "rate_limited"), ("broken", 502, "provider_error"),
    ("retired", 502, "model_gone"), ("bad-key", 502, "key_rejected"), ("echo-error", 400, "bad_request"),
    ("nonsense", 502, "bad_reply"), ("redirect", 502, "provider_error")])
def test_each_failure_has_its_own_kind(new_app, model, status, kind):
    app = new_app()
    r = app.ask(model=f"fake/{model}")
    assert (r.status_code, code(r)) == (status, kind)
    assert [(row["status"], row["http_status"]) for row in app.records()] == [(kind, status)]


def test_provider_wait_time_is_passed_on(new_app):
    assert new_app().ask(model="fake/rate-limited").headers["retry-after"] == "7"


def test_provider_error_text_is_not_passed_on(new_app):
    assert "my secret" not in new_app().ask("my secret", model="fake/echo-error").text


def test_redirects_are_not_followed(new_app):
    fake_provider.app.state.stolen = False
    new_app().ask(model="fake/redirect")
    assert fake_provider.app.state.stolen is False


def test_an_unreachable_provider(new_app, make_settings):
    app = new_app()
    with serve(create_app(make_settings(fake_base_url="http://127.0.0.1:1/v1"))) as url:
        r = app.ask(url=url)
    assert (r.status_code, code(r)) == (502, "unreachable")


@pytest.mark.parametrize("extra", [{"base_url": "http://169.254.169.254"}, {"api_base": "http://localhost"},
                                   {"app_id": "someone-else"}, {"stream": True}, {"tools": []}, {"n": 5},
                                   {"temperature": 3}, {"temperature": "0"}, {"max_tokens": 0},
                                   {"reasoning_effort": "extreme"}, {"messages": []},
                                   {"messages": [{"role": "tool", "content": "x"}]},
                                   {"messages": [{"role": "user", "content": [{"type": "image_url"}]}]}])
def test_anything_not_on_the_list_is_refused(new_app, extra):
    app, before = new_app(), fake_provider.app.state.calls
    r = app.ask(**extra)
    assert (r.status_code, code(r)) == (400, "invalid_request")
    assert fake_provider.app.state.calls == before


def test_streaming_refusal_is_clear(new_app):
    assert new_app().ask(stream=True).json()["error"]["message"] == "Streaming replies are not supported."


@pytest.mark.parametrize("body", [b"", b"not json", b"[]", b'{"model":1}', b"[" * 100_000, b"\xff\xfe",
                                  b'{"model":"fake/ok","messages":[{"role":"user","content":"\\ud800"}]}'])
def test_broken_bodies_get_a_400(new_app, body):
    app = new_app()
    r = httpx.post(f"{app.url}/v1/chat/completions", content=body, headers={"Authorization": f"Bearer {app.key}"})
    assert (r.status_code, code(r)) == (400, "invalid_request")


def test_model_must_be_approved_for_the_app(new_app):
    app = new_app()
    for model in ("openai/gpt-oss-120b", "someone's private words"):  # known but not approved; not a model
        r = app.ask(model=model)
        assert (r.status_code, code(r)) == (403, "model_not_allowed")
    assert [row["model"] for row in app.records()] == [None, None]  # what was typed is not kept


def test_too_large(new_app):
    app = new_app(max_input_chars=10)
    assert app.ask("x" * 10).status_code == 200
    assert code(app.ask("x" * 11)) == "too_large"
    assert app.ask("x" * 300_000).status_code == 413


def test_the_reply_still_arrives_when_the_record_cannot_be_saved(new_app, monkeypatch):
    async def fail(*args, **kwargs):
        raise OSError("disk full")
    monkeypatch.setattr(records, "save", fail)
    app = new_app()
    assert app.ask().status_code == 200 and app.records() == []


def test_a_call_is_always_recorded_against_the_key_that_made_it(new_app):
    one, two = new_app(), new_app()
    httpx.post(f"{one.url}/v1/chat/completions?app_id={two.id}", headers={
        "Authorization": f"Bearer {one.key}", "X-App-Id": str(two.id)},
        json={"model": "fake/ok", "messages": [{"role": "user", "content": "hi"}]})
    assert len(one.records()) == 1 and two.records() == []


def test_one_app_cannot_use_up_anothers_limits(new_app):
    one, two = new_app(requests_per_day=1), new_app(requests_per_day=1)
    assert [one.ask().status_code, one.ask().status_code, two.ask().status_code] == [200, 429, 200]


def test_no_route_lists_records(signalbox_url):
    for path in ("/docs", "/openapi.json", "/v1/records", "/v1/apps"):
        assert httpx.get(signalbox_url + path).status_code == 404


def test_a_crash_gives_a_plain_500(new_app, monkeypatch):
    def crash(*args):
        raise RuntimeError("secret inside the error")
    monkeypatch.setattr("signalbox.gateway.parse", crash)
    r = new_app().ask()
    assert r.status_code == 500 and code(r) == "internal_error" and "secret" not in r.text

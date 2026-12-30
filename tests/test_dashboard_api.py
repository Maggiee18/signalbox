"""What the dashboard reads: owner only, one app at a time, with honest numbers."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from conftest import code

SCRIPT = "<script>alert(1)</script>"


def add(database, app, status="ok", ago=timedelta(0), ms=100, switched=False):
    database.execute(
        "INSERT INTO call_records (id, app_id, created_at, model, status, http_status, prompt_tokens, "
        "completion_tokens, total_ms, provider_ms, cost_usd, switched) "
        "VALUES (%s,%s,now() - %s,'fake/ok',%s,%s,10,5,%s,%s,0.01,%s)",
        (uuid.uuid4(), app.id, ago, status, 200 if status == "ok" else 502, ms, ms, switched))


def test_every_route_needs_the_owner(visitor, new_app):
    app, stranger = new_app(), visitor()
    base = f"/api/apps/{app.name}"
    for method, path in (("GET", "/api/apps"), ("GET", f"{base}/usage"), ("GET", f"{base}/calls"),
                         ("GET", f"{base}/keys"), ("POST", f"{base}/keys"),
                         ("DELETE", f"{base}/keys/{uuid.uuid4()}")):
        r = stranger.request(method, path)
        assert r.status_code == 401 and code(r) == "signed_out", path
        # an app's key opens the gateway, never the dashboard
        assert stranger.request(method, path, headers={"Authorization": f"Bearer {app.key}"}).status_code == 401


def test_usage_adds_up(owner, new_app, database):
    app = new_app()
    for ms in range(1, 101):
        add(database, app, ms=ms, status="timeout" if ms <= 4 else "ok", switched=ms == 1)
    add(database, app, status="limit_reached", ms=1)
    usage = owner.get(f"/api/apps/{app.name}/usage?days=7").json()
    total = usage["total"]
    assert (total["calls"], total["errors"], total["switches"]) == (101, 5, 1)
    assert (total["typical_ms"], total["slowest_5_ms"]) == (50, 95)
    assert total["cost_usd"] == pytest.approx(1.01)
    assert usage["problems"] == [{"status": "timeout", "calls": 4}, {"status": "limit_reached", "calls": 1}]


def test_usage_shows_only_the_named_app(owner, new_app, database):
    one, two = new_app(), new_app()
    add(database, one)
    assert owner.get(f"/api/apps/{two.name}/usage").json()["total"]["calls"] == 0
    assert owner.get(f"/api/apps/{two.name}/calls").json()["calls"] == []


def test_usage_has_every_day_and_joins_old_totals(owner, new_app, database):
    app = new_app()
    add(database, app)
    old = (datetime.now(UTC) - timedelta(days=60)).date()
    database.execute("INSERT INTO daily_totals VALUES (%s, %s, 'm', 7, 2, 1, 70, 35, 0.5, 40, 90)", (app.id, old))
    assert len(owner.get(f"/api/apps/{app.name}/usage?days=7").json()["days"]) == 7
    usage = owner.get(f"/api/apps/{app.name}/usage?days=90").json()
    assert len(usage["days"]) == 90
    day = next(d for d in usage["days"] if d["day"] == old.isoformat())
    assert (day["calls"], day["errors"], day["cost_usd"], day["typical_ms"]) == (7, 2, 0.5, 40)
    assert usage["total"]["calls"] == 8
    assert usage["total"]["typical_ms"] is None  # can't be worked out from daily totals, so it isn't guessed


@pytest.mark.parametrize("days", ["0", "1", "8", "-1", "x", "99999"])
def test_only_offered_periods(owner, new_app, days):
    assert owner.get(f"/api/apps/{new_app().name}/usage?days={days}").status_code == 422


def test_calls_come_newest_first_in_pages(owner, new_app, database):
    app = new_app()
    for i in range(60):
        add(database, app, ago=timedelta(minutes=i), ms=i)
    first = owner.get(f"/api/apps/{app.name}/calls").json()
    second = owner.get(f"/api/apps/{app.name}/calls", params={"before": first["next"]}).json()
    assert [c["total_ms"] for c in first["calls"] + second["calls"]] == list(range(60))
    assert second["next"] is None


def test_calls_can_show_only_failures(owner, new_app, database):
    app = new_app()
    add(database, app)
    add(database, app, status="timeout")
    assert [c["status"] for c in owner.get(f"/api/apps/{app.name}/calls?failed=true").json()["calls"]] == ["timeout"]


def test_the_warning_appears_after_three_failures_and_clears(owner, new_app, database):
    app = new_app()

    def trouble():
        return next(a for a in owner.get("/api/apps").json()["apps"] if a["name"] == app.name)["trouble"]
    assert trouble() is None
    add(database, app, ago=timedelta(minutes=9))
    for minutes in (8, 7):
        add(database, app, status="timeout", ago=timedelta(minutes=minutes))
    assert trouble() is None
    add(database, app, status="provider_error", ago=timedelta(minutes=6))
    assert trouble()["status"] == "provider_error" and trouble()["failed_in_a_row"] == 3
    add(database, app, ago=timedelta(minutes=5))
    assert trouble() is None


def test_app_list_has_today_and_limits(owner, new_app):
    app = new_app(requests_per_day=77)
    app.ask()
    shown = next(a for a in owner.get("/api/apps").json()["apps"] if a["name"] == app.name)
    assert shown["today"]["calls"] == 1 and shown["limits"]["requests_per_day"] == 77
    assert "fake/ok" in shown["models"]


def test_keys_can_be_made_listed_and_revoked(owner, new_app):
    app = new_app()
    path = f"/api/apps/{app.name}/keys"
    made = owner.post(path).json()
    assert app.ask(key=made["key"]).status_code == 200
    listed = owner.get(path)
    assert made["key"] not in listed.text and {k["hint"] for k in listed.json()["keys"]} == {
        app.key[:10], made["key"][:10]}
    assert owner.delete(f"{path}/{made['id']}").status_code == 200
    assert app.ask(key=made["key"]).status_code == 401 and app.ask().status_code == 200


def test_a_key_cannot_be_revoked_through_another_app(owner, new_app):
    one, two = new_app(), new_app()
    key_id = owner.get(f"/api/apps/{one.name}/keys").json()["keys"][0]["id"]
    assert owner.delete(f"/api/apps/{two.name}/keys/{key_id}").status_code == 404
    assert one.ask().status_code == 200


def test_unknown_app_and_odd_input(owner):
    for path in ("/api/apps/nobody/usage", f"/api/apps/{SCRIPT}/calls", "/api/apps/' OR 1=1 --/usage"):
        r = owner.get(path)
        assert r.status_code == 404 and SCRIPT not in r.text


def test_script_text_is_sent_as_data_not_as_a_page(owner, new_app, database):
    app = new_app()
    database.execute("UPDATE apps SET models = %s WHERE id = %s", ([SCRIPT], app.id))
    r = owner.get("/api/apps")
    assert r.headers["content-type"] == "application/json" and r.headers["x-content-type-options"] == "nosniff"

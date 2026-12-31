"""A day starts at midnight in India, everywhere: limits, charts, today's numbers and the clean up."""

import uuid
from datetime import UTC, date, datetime, timedelta

import pytest
from conftest import code

from signalbox import days
from signalbox.records import cutoff

# 18:29 UTC is 23:59 in India, and 18:30 UTC is the next midnight there
BEFORE, MIDNIGHT = datetime(2026, 12, 29, 18, 29, tzinfo=UTC), datetime(2026, 12, 29, 18, 30, tzinfo=UTC)


@pytest.fixture
def clock(monkeypatch):
    return lambda moment: monkeypatch.setattr(days, "now", lambda: moment)


def add(database, app, when):
    database.execute("INSERT INTO call_records (id, app_id, created_at, model, status, http_status, prompt_tokens, "
                     "completion_tokens, total_ms, cost_usd) VALUES (%s,%s,%s,'m','ok',200,10,5,100,0.001)",
                     (uuid.uuid4(), app.id, when))


def test_the_day_changes_at_midnight_in_india(clock):
    clock(BEFORE)
    assert days.today() == date(2026, 12, 29) and days.seconds_left() == 60
    clock(MIDNIGHT)
    assert days.today() == date(2026, 12, 30) and days.seconds_left() == 86400
    assert days.midnight() == MIDNIGHT


def test_the_daily_limit_resets_at_midnight_in_india(new_app, clock):
    app = new_app(requests_per_day=1)
    clock(BEFORE)
    assert app.ask().status_code == 200
    refused = app.ask()
    assert code(refused) == "limit_reached" and refused.headers["retry-after"] == "60"
    clock(MIDNIGHT)
    assert app.ask().status_code == 200


def test_charts_and_today_use_the_same_day_as_the_limits(owner, new_app, database, clock):
    app = new_app()
    add(database, app, BEFORE)
    add(database, app, MIDNIGHT)
    add(database, app, MIDNIGHT + timedelta(hours=1))
    clock(MIDNIGHT + timedelta(hours=2))
    shown = owner.get(f"/api/apps/{app.name}/usage?days=7").json()["days"]
    assert [(d["day"], d["calls"]) for d in shown[-2:]] == [("2026-12-29", 1), ("2026-12-30", 2)]
    listed = next(a for a in owner.get("/api/apps").json()["apps"] if a["name"] == app.name)
    assert listed["today"]["calls"] == 2


def test_the_clean_up_cuts_at_midnight_in_india_and_names_the_same_day(cli, new_app, database, clock):
    clock(MIDNIGHT + timedelta(hours=2))
    edge = MIDNIGHT - timedelta(days=29)
    assert cutoff() == edge
    app = new_app()
    add(database, app, edge - timedelta(minutes=1))
    add(database, app, edge - timedelta(hours=23))
    add(database, app, edge)
    cli("clean-up")
    totals = database.execute("SELECT day, calls FROM daily_totals WHERE app_id = %s", (app.id,)).fetchall()
    assert totals == [(date(2026, 11, 30), 2)] and len(app.records()) == 1

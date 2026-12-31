"""Records become daily totals after 30 days."""

import uuid
from datetime import UTC, datetime, timedelta

from signalbox import days
from signalbox.records import cutoff


def add(database, app, when, ms, status="ok", switched=False):
    database.execute("INSERT INTO call_records (id, app_id, created_at, model, status, http_status, prompt_tokens, "
                     "completion_tokens, total_ms, cost_usd, switched) VALUES (%s,%s,%s,'m',%s,200,10,5,%s,0.001,%s)",
                     (uuid.uuid4(), app.id, when, status, ms, switched))


def test_nothing_older_than_30_days_survives_a_daily_run(monkeypatch):
    just_after_midnight = datetime(2026, 12, 30, 18, 35, tzinfo=UTC)  # 00:05 in India
    monkeypatch.setattr(days, "now", lambda: just_after_midnight)
    next_run = just_after_midnight + timedelta(days=1)
    assert next_run - cutoff() <= timedelta(days=30, minutes=5)


def test_old_records_are_rolled_up_once_and_recent_ones_kept(cli, new_app, database):
    app = new_app()
    old = datetime.now(UTC).replace(hour=12) - timedelta(days=40)
    for ms in range(1, 101):
        add(database, app, old, ms, status="timeout" if ms <= 3 else "ok", switched=ms == 1)
    edge = cutoff()
    add(database, app, edge - timedelta(seconds=1), 7)
    add(database, app, edge, 8)
    cli("clean-up")
    cli("clean-up")
    assert [r["total_ms"] for r in app.records()] == [8]
    totals = database.execute("SELECT day, calls, errors, switches, prompt_tokens, completion_tokens, cost_usd::float, "
                              "typical_ms, slowest_5_ms FROM daily_totals WHERE app_id = %s ORDER BY day",
                              (app.id,)).fetchall()
    assert totals[0] == (old.date(), 100, 3, 1, 1000, 500, 0.1, 50, 95)
    assert len(totals) == 2 and totals[1][1] == 1

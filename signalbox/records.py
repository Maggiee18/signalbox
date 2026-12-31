"""Call records: saved after each call, rolled into daily totals after 30 days, deleted with the app."""

import uuid

from sqlalchemy import delete, insert, text

from signalbox import days
from signalbox.db import apps, call_records

KEEP_DAYS = 30

ROLL_UP = text(f"""
INSERT INTO daily_totals (app_id, day, model, calls, errors, switches, prompt_tokens, completion_tokens,
                          cost_usd, typical_ms, slowest_5_ms)
SELECT app_id, {days.SQL_DAY}, COALESCE(model, ''), count(*),
       count(*) FILTER (WHERE status <> 'ok'), count(*) FILTER (WHERE switched),
       COALESCE(sum(prompt_tokens), 0), COALESCE(sum(completion_tokens), 0), COALESCE(sum(cost_usd), 0),
       percentile_disc(0.5) WITHIN GROUP (ORDER BY total_ms),
       percentile_disc(0.95) WITHIN GROUP (ORDER BY total_ms)
FROM call_records WHERE created_at < :cutoff
GROUP BY 1, 2, 3
""")  # noqa: S608


async def save(conn, **values):
    await conn.execute(insert(call_records).values(id=uuid.uuid4(), **values))


def cutoff():
    """A midnight, so a day is always rolled up whole and only once. Run daily, nothing outlives 30 days."""
    return days.midnight(KEEP_DAYS - 1)


async def clean_up(conn):
    """Turn old records into daily totals and delete them. One transaction, so it is all or nothing."""
    await conn.execute(text("SELECT pg_advisory_xact_lock(7201)"))  # two runs at once take turns
    before = cutoff()
    await conn.execute(ROLL_UP, {"cutoff": before})
    return (await conn.execute(delete(call_records).where(call_records.c.created_at < before))).rowcount


async def delete_app(conn, app_id):
    """Delete an app. Its keys, records and totals go with it (ON DELETE CASCADE)."""
    return (await conn.execute(delete(apps).where(apps.c.id == app_id))).rowcount

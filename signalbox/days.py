"""When a day starts. Limits, charts, today's numbers and the clean up all ask here, so they always agree.

Every time is still stored as an exact moment. The zone only decides which day that moment belongs to.
Don't move ZONE west once old records have become daily totals: part of a day would be totalled twice,
and the clean up would refuse to run.
"""

from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

ZONE = ZoneInfo("Asia/Kolkata")
SQL_DAY = f"(created_at AT TIME ZONE '{ZONE.key}')::date"  # the same day, worked out by PostgreSQL


def now():
    return datetime.now(UTC)


def today():
    return now().astimezone(ZONE).date()


def midnight(days_ago=0):
    """The moment today started, or an earlier day."""
    return datetime.combine(today() - timedelta(days=days_ago), time(), ZONE)


def seconds_left():
    """Until the next midnight, when the daily limits reset."""
    return int((midnight(-1) - now()).total_seconds()) or 1

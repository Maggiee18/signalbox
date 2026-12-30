"""What the dashboard reads. Every route needs the owner's session, and names the one app it is about."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select, text

from signalbox import keys
from signalbox.db import app_keys, apps
from signalbox.gateway import Refused
from signalbox.owner import ChangingSession, signed_in

router = APIRouter(prefix="/api/apps", dependencies=[Depends(signed_in)])

LIMITS = ("requests_per_minute", "requests_per_day", "tokens_per_day", "cost_per_day_usd", "max_input_chars")
FAILURES_BEFORE_WARNING = 3
PAGE = 50

ALL_APPS = text("""
SELECT a.*, today.calls, today.errors, today.tokens, today.cost_usd, last.status AS last_status,
       last.created_at AS last_at, last.switched_from, last.switch_reason, streak.failed
FROM apps a
CROSS JOIN LATERAL (
    SELECT count(*) AS calls, count(*) FILTER (WHERE status <> 'ok') AS errors,
           COALESCE(sum(prompt_tokens + completion_tokens), 0) AS tokens, COALESCE(sum(cost_usd), 0) AS cost_usd
    FROM call_records WHERE app_id = a.id AND created_at >= :today) today
LEFT JOIN LATERAL (
    SELECT status, created_at, switched_from, switch_reason FROM call_records
    WHERE app_id = a.id ORDER BY created_at DESC, id DESC LIMIT 1
    ) last ON true
CROSS JOIN LATERAL (
    SELECT count(*) AS failed FROM call_records WHERE app_id = a.id AND created_at > COALESCE(
        (SELECT max(created_at) FROM call_records WHERE app_id = a.id AND status = 'ok'), '-infinity')) streak
ORDER BY a.name
""")

NUMBERS = """count(*) AS calls, count(*) FILTER (WHERE status <> 'ok') AS errors,
    count(*) FILTER (WHERE switched) AS switches, COALESCE(sum(prompt_tokens), 0) AS prompt_tokens,
    COALESCE(sum(completion_tokens), 0) AS completion_tokens, COALESCE(sum(cost_usd), 0) AS cost_usd,
    percentile_disc(0.5) WITHIN GROUP (ORDER BY total_ms) AS typical_ms,
    percentile_disc(0.95) WITHIN GROUP (ORDER BY total_ms) AS slowest_5_ms"""
MINE = "FROM call_records WHERE app_id = :app_id AND created_at >= :since"
# Fixed text only. Every value travels separately as a parameter.
TOTAL = text(f"SELECT {NUMBERS} {MINE}")  # noqa: S608
BY_DAY = text(f"SELECT (created_at AT TIME ZONE 'UTC')::date AS day, {NUMBERS} {MINE} GROUP BY 1")  # noqa: S608
PROBLEMS = text(f"SELECT status, count(*) AS calls {MINE} AND status <> 'ok' "  # noqa: S608
                "GROUP BY status ORDER BY calls DESC, status")
SWITCHES = text(f"SELECT switch_reason AS status, count(*) AS calls {MINE} AND switched "  # noqa: S608
                "GROUP BY switch_reason ORDER BY calls DESC, switch_reason")
# Records older than 30 days exist only as these totals. Speeds of two models can't be merged, so they stay empty.
OLD_DAYS = text("""
SELECT day, sum(calls) AS calls, sum(errors) AS errors, sum(switches) AS switches,
       sum(prompt_tokens) AS prompt_tokens, sum(completion_tokens) AS completion_tokens, sum(cost_usd) AS cost_usd,
       CASE WHEN count(*) = 1 THEN min(typical_ms) END AS typical_ms,
       CASE WHEN count(*) = 1 THEN min(slowest_5_ms) END AS slowest_5_ms
FROM daily_totals WHERE app_id = :app_id AND day >= :since GROUP BY day
""")
CALLS = text("""
SELECT id, created_at, model, status, http_status, prompt_tokens, completion_tokens, total_ms, cost_usd, switched,
       switched_from, switch_reason
FROM call_records
WHERE app_id = :app_id AND (NOT :failed OR status <> 'ok')
  AND (CAST(:at AS timestamptz) IS NULL OR (created_at, id) < (CAST(:at AS timestamptz), CAST(:id AS uuid)))
ORDER BY created_at DESC, id DESC LIMIT :limit
""")

SUMS = ("calls", "errors", "switches", "prompt_tokens", "completion_tokens", "cost_usd")
SPEEDS = ("typical_ms", "slowest_5_ms")


async def connection(request: Request):
    async with request.app.state.engine.begin() as conn:
        yield conn


Conn = Annotated[object, Depends(connection, scope="function")]  # saved before the reply is sent


async def named_app(name: str, conn: Conn):
    app = (await conn.execute(select(apps).where(apps.c.name == name))).one_or_none()
    if not app:
        raise Refused(404, "no_such_app", "There is no app with that name.")
    return app


App = Annotated[object, Depends(named_app)]


def midnight():
    return datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)


def numbers(row):
    return {**{k: (float if k == "cost_usd" else int)(row[k]) for k in SUMS}, **{k: row[k] for k in SPEEDS}}


@router.get("")
async def all_apps(conn: Conn):
    def show(r):
        failing = r.failed >= FAILURES_BEFORE_WARNING
        return {"name": r.name, "models": r.models, "backup_model": r.backup_model,
                "limits": {k: float(getattr(r, k)) for k in LIMITS},
                "today": {"calls": r.calls, "errors": r.errors, "tokens": int(r.tokens),
                          "cost_usd": float(r.cost_usd)},
                "last_call_at": r.last_at,
                "trouble": {"status": r.last_status, "failed_in_a_row": r.failed, "last_at": r.last_at}
                if failing else None,
                "on_backup": {"main": r.switched_from, "reason": r.switch_reason, "at": r.last_at}
                if r.switched_from and r.last_status == "ok" else None}
    return {"apps": [show(r) for r in await conn.execute(ALL_APPS, {"today": midnight()})]}


@router.get("/{name}/usage")
async def usage(app: App, conn: Conn, days: Literal["7", "30", "90"] = "7"):
    since = midnight() - timedelta(days=int(days) - 1)
    asked = {"app_id": app.id, "since": since}
    recent = {r["day"]: r for r in (await conn.execute(BY_DAY, asked)).mappings()}
    old = {r["day"]: r for r in (await conn.execute(OLD_DAYS, {**asked, "since": since.date()})).mappings()}
    found = {day: numbers(row) for day, row in {**old, **recent}.items()}
    nothing = {**dict.fromkeys(SUMS, 0), **dict.fromkeys(SPEEDS)}
    series = [{"day": day, **found.get(day, nothing)}
              for day in (since.date() + timedelta(days=i) for i in range(int(days)))]
    exact = (await conn.execute(TOTAL, asked)).mappings().one()
    total = {**{k: sum(d[k] for d in series) for k in SUMS}, **{k: None if old else exact[k] for k in SPEEDS}}
    problems = [dict(r) for r in (await conn.execute(PROBLEMS, asked)).mappings()]
    switches = [dict(r) for r in (await conn.execute(SWITCHES, asked)).mappings()]
    return {"days": series, "total": total, "problems": problems, "switch_reasons": switches}


@router.get("/{name}/calls")
async def calls(app: App, conn: Conn, before: str = "", failed: bool = False):
    at = last_id = None
    if before:
        try:
            when, _, last = before.partition("_")
            at, last_id = datetime.fromisoformat(when), uuid.UUID(last)
        except ValueError:
            raise Refused(422, "invalid_request", "That page doesn't exist.") from None
    rows = (await conn.execute(CALLS, {"app_id": app.id, "failed": failed, "at": at, "id": last_id,
                                       "limit": PAGE + 1})).mappings().all()
    shown = rows[:PAGE]
    more = f"{shown[-1]['created_at'].astimezone(UTC).isoformat()}_{shown[-1]['id']}" if len(rows) > PAGE else None
    return {"calls": [{**r, "cost_usd": None if r["cost_usd"] is None else float(r["cost_usd"])} for r in shown],
            "next": more}


@router.get("/{name}/keys")
async def list_keys(app: App, conn: Conn):
    rows = await conn.execute(select(app_keys.c.id, app_keys.c.hint, app_keys.c.created_at, app_keys.c.revoked_at)
                              .where(app_keys.c.app_id == app.id).order_by(app_keys.c.created_at.desc()))
    return {"keys": [dict(r) for r in rows.mappings()]}


@router.post("/{name}/keys", status_code=201)
async def create_key(session: ChangingSession, app: App, conn: Conn):
    key_id = uuid.uuid4()
    return {"id": key_id, "key": await keys.create_key(conn, app.id, key_id)}


@router.delete("/{name}/keys/{key_id}")
async def revoke_key(session: ChangingSession, app: App, conn: Conn, key_id: uuid.UUID):
    if not await keys.revoke_key_by_id(conn, app.id, key_id):
        raise Refused(404, "no_such_key", "This app has no working key like that.")
    return {"revoked": True}

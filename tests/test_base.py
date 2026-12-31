"""Settings, health checks and tables."""

import httpx
import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from conftest import DATABASE_URL, serve
from sqlalchemy import create_engine

from signalbox.app import create_app
from signalbox.config import ConfigError, Settings
from signalbox.db import driver_url, metadata

NOWHERE = "127.0.0.1:1"
LONG = "an invented login secret for tests"

# Every column in the database. Adding one means adding it here, which is the moment to ask
# whether it could hold someone's message or personal details.
APPROVED_COLUMNS = {
    "apps": "id name models requests_per_minute requests_per_day tokens_per_day cost_per_day_usd max_input_chars "
            "created_at backup_model",
    "app_keys": "id app_id hint key_hash created_at revoked_at",
    "call_records": "id app_id created_at model status http_status prompt_tokens completion_tokens total_ms "
                    "provider_ms cost_usd switched switched_from switch_reason",
    "daily_totals": "app_id day model calls errors switches prompt_tokens completion_tokens cost_usd typical_ms "
                    "slowest_5_ms",
    "owners": "id email password_hash failed_logins locked_until created_at code_salt code_step only_one",
    "sessions": "token_hash owner_id created_at last_seen_at expires_at",
    "alembic_version": "version_num",
}


def test_health_and_ready(signalbox_url):
    assert httpx.get(f"{signalbox_url}/healthz").json() == {"status": "ok"}
    ready = httpx.get(f"{signalbox_url}/readyz")
    assert ready.status_code == 200 and ready.json() == {"ready": True, "postgresql": True, "redis": True}


@pytest.mark.parametrize("broken,setting", [("redis", {"redis_url": f"redis://{NOWHERE}"}),
                                            ("postgresql", {"database_url": f"postgresql://x:y@{NOWHERE}/test"})])
def test_not_ready_when_a_store_is_down(make_settings, database, counters, broken, setting):
    with serve(create_app(make_settings(**setting))) as url:
        ready = httpx.get(f"{url}/readyz", timeout=10)
        assert ready.status_code == 503 and ready.json()[broken] is False
        assert httpx.get(f"{url}/healthz").status_code == 200  # still running, so don't restart it


def test_every_column_was_approved(database):
    rows = database.execute("SELECT table_name, column_name FROM information_schema.columns "
                            "WHERE table_schema = 'public'").fetchall()
    assert set(rows) == {(table, c) for table, columns in APPROVED_COLUMNS.items() for c in columns.split()}


def test_migrations_match_the_code(database):
    engine = create_engine(driver_url(DATABASE_URL))
    with engine.connect() as conn:
        assert compare_metadata(MigrationContext.configure(conn), metadata) == []
    engine.dispose()


BASE = {"DATABASE_URL": "postgresql://u:hunter2@db/x", "REDIS_URL": "redis://r"}


@pytest.mark.parametrize("env", [{}, BASE, {**BASE, "GROQ_API_KEY": "k"},
                                 {**BASE, "GROQ_API_KEY": "k", "LOGIN_SECRET": "too short"},
                                 {**BASE, "GROQ_API_KEY": "k", "LOGIN_SECRET": LONG, "FAKE_BASE_URL": f"http://{NOWHERE}"},
                                 {**BASE, "GROQ_API_KEY": "k", "LOGIN_SECRET": LONG, "SIGNALBOX_ENV": "prod"}])
def test_unsafe_settings_stop_the_start(env):
    with pytest.raises(ConfigError):
        Settings.from_env(env)


def test_settings_never_print_secrets():
    shown = repr(Settings.from_env({**BASE, "GROQ_API_KEY": "gsk_secret", "LOGIN_SECRET": LONG}))
    assert LONG not in shown and "gsk_secret" not in shown and "hunter2" not in shown



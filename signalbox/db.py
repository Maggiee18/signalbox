"""Tables and the database connection. No table has a column for message or reply text."""

from sqlalchemy import (
    ARRAY,
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    Numeric,
    Table,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.ext.asyncio import create_async_engine

metadata = MetaData()

apps = Table(
    "apps", metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("name", Text, nullable=False, unique=True),
    Column("models", ARRAY(Text), nullable=False),  # the only models this app may use
    Column("requests_per_minute", Integer, nullable=False),
    Column("requests_per_day", Integer, nullable=False),
    Column("tokens_per_day", BigInteger, nullable=False),
    Column("cost_per_day_usd", Numeric(12, 6), nullable=False),
    Column("max_input_chars", Integer, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("backup_model", Text),  # approved only for when the main model fails; empty means never switch
    CheckConstraint("requests_per_minute > 0 AND requests_per_day > 0 AND tokens_per_day > 0 "
                    "AND cost_per_day_usd > 0 AND max_input_chars > 0", name="limits_are_positive"),
)

app_keys = Table(
    "app_keys", metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("app_id", ForeignKey("apps.id", ondelete="CASCADE"), nullable=False, index=True),
    Column("hint", Text, nullable=False),  # first characters, so the owner can tell keys apart
    Column("key_hash", Text, nullable=False, unique=True),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("revoked_at", DateTime(timezone=True)),
)

call_records = Table(
    "call_records", metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("app_id", ForeignKey("apps.id", ondelete="CASCADE"), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("model", Text),               # empty when the app asked for a model it may not use
    Column("status", Text, nullable=False),  # "ok" or the kind of failure
    Column("http_status", Integer, nullable=False),
    Column("prompt_tokens", Integer),
    Column("completion_tokens", Integer),
    Column("total_ms", Integer, nullable=False),
    Column("provider_ms", Integer),
    Column("cost_usd", Numeric(12, 6)),
    Column("switched", Boolean, nullable=False, server_default="false"),
    Column("switched_from", Text),  # the model that failed or was skipped
    Column("switch_reason", Text),  # and why
    Index("ix_call_records_app_id_created_at", "app_id", "created_at"),
    Index("ix_call_records_created_at", "created_at"),
)

daily_totals = Table(
    "daily_totals", metadata,
    Column("app_id", ForeignKey("apps.id", ondelete="CASCADE"), primary_key=True),
    Column("day", Date, primary_key=True),
    Column("model", Text, primary_key=True),
    Column("calls", Integer, nullable=False),
    Column("errors", Integer, nullable=False),
    Column("switches", Integer, nullable=False),
    Column("prompt_tokens", BigInteger, nullable=False),
    Column("completion_tokens", BigInteger, nullable=False),
    Column("cost_usd", Numeric(14, 6), nullable=False),
    Column("typical_ms", Integer, nullable=False),   # half of calls were faster than this
    Column("slowest_5_ms", Integer, nullable=False),  # 95% of calls were faster than this
)

owners = Table(
    "owners", metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("email", Text, nullable=False, unique=True),
    Column("password_hash", Text, nullable=False),
    Column("failed_logins", Integer, nullable=False, server_default="0"),
    Column("locked_until", DateTime(timezone=True)),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("code_salt", Text),        # empty until an authenticator app is set up
    Column("code_step", BigInteger),  # the last code used, so no code works twice
    # always true and unique, so the database itself refuses a second owner
    Column("only_one", Boolean, nullable=False, unique=True, server_default="true"),
    CheckConstraint("only_one", name="there_is_one_owner"),
)

sessions = Table(
    "sessions", metadata,
    Column("token_hash", Text, primary_key=True),
    Column("owner_id", ForeignKey("owners.id", ondelete="CASCADE"), nullable=False, index=True),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("last_seen_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("expires_at", DateTime(timezone=True), nullable=False),
)


def driver_url(url):
    return "postgresql+psycopg://" + url.split("://", 1)[1]


def make_engine(url):
    # hide_parameters keeps stored values out of database error messages, and so out of logs
    return create_async_engine(driver_url(url), hide_parameters=True, pool_pre_ping=True, pool_size=10,
                               pool_timeout=3, connect_args={"connect_timeout": 3})

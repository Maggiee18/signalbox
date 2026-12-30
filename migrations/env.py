"""Runs database changes. The address comes from DATABASE_URL, never from a file."""

import os

from alembic import context
from sqlalchemy import create_engine

from signalbox.db import driver_url, metadata

engine = create_engine(driver_url(os.environ["DATABASE_URL"]), hide_parameters=True)
with engine.connect() as connection:
    context.configure(connection=connection, target_metadata=metadata)
    with context.begin_transaction():
        context.run_migrations()
engine.dispose()

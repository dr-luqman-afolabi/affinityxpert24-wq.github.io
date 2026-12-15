"""Alembic environment. Run migrations with a role that may CREATE EXTENSION / DDL (jeted_migrator or superuser)."""

import os

from sqlalchemy import create_engine, pool

from alembic import context

config = context.config
url = os.environ.get("JETED_MIGRATION_URL") or config.get_main_option("sqlalchemy.url")
if not url:
    raise SystemExit("Set JETED_MIGRATION_URL (e.g. postgresql+psycopg://postgres@127.0.0.1:5432/jeted)")

with create_engine(url, poolclass=pool.NullPool).connect() as connection:
    context.configure(connection=connection, target_metadata=None)
    with context.begin_transaction():
        context.run_migrations()

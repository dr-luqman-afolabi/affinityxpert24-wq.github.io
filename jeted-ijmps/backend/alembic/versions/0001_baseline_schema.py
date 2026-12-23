"""Baseline schema: executes backend/schema.sql (the reviewed design) in one transaction.

After this baseline is released, NEVER edit schema.sql for released databases: add a new migration instead.

Revision ID: 0001
Revises:
"""

import os
from pathlib import Path

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

SCHEMA = Path(__file__).resolve().parents[2] / "schema.sql"


def upgrade() -> None:
    # psycopg treats a lone % as a parameter marker; the schema legitimately contains % (RAISE EXCEPTION formats).
    op.get_bind().exec_driver_sql(SCHEMA.read_text(encoding="utf-8").replace("%", "%%"))


def downgrade() -> None:
    if os.environ.get("JETED_ENV", "dev") == "production":
        raise RuntimeError("Refusing to drop the schema in production. Restore from backup instead.")
    # Drop only what the baseline created; alembic_version must survive so Alembic can record this step.
    op.execute("""
    DO $$ DECLARE r record; BEGIN
      FOR r IN SELECT c.relname, c.relkind FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
               WHERE n.nspname = 'public' AND c.relkind IN ('v','r') AND c.relname <> 'alembic_version' LOOP
        EXECUTE format('DROP %s IF EXISTS %I CASCADE', CASE r.relkind WHEN 'v' THEN 'VIEW' ELSE 'TABLE' END, r.relname);
      END LOOP;
      FOR r IN SELECT p.oid::regprocedure AS sig FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
               WHERE n.nspname = 'public'
                 AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.objid = p.oid AND d.deptype = 'e') LOOP
        EXECUTE 'DROP FUNCTION IF EXISTS ' || r.sig || ' CASCADE';
      END LOOP;
      FOR r IN SELECT t.typname FROM pg_type t JOIN pg_namespace n ON n.oid = t.typnamespace
               WHERE n.nspname = 'public' AND t.typtype = 'e' LOOP
        EXECUTE format('DROP TYPE IF EXISTS %I CASCADE', r.typname);
      END LOOP;
    END $$;
    """)

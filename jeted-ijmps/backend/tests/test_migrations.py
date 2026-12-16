"""Alembic migrations must go up and down repeatedly on a clean database. Needs PostgreSQL 16."""

from __future__ import annotations

import os
import subprocess
import sys
import uuid
from pathlib import Path

import psycopg
import pytest

from tests.conftest import ADMIN_URL, _swap_db

BACKEND = Path(__file__).resolve().parent.parent


def alembic(url: str, *args: str, env_extra: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    env = dict(
        os.environ, JETED_MIGRATION_URL=url.replace("postgresql://", "postgresql+psycopg://", 1), **(env_extra or {})
    )
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args], cwd=BACKEND, env=env, check=False, capture_output=True, text=True
    )


@pytest.fixture()
def scratch(db_url: str):  # db_url ensures the server is reachable (or skips)
    with psycopg.connect(ADMIN_URL, autocommit=True) as admin:
        name = "jeted_mig_" + uuid.uuid4().hex[:8]
        admin.execute(f'CREATE DATABASE "{name}"')
        yield _swap_db(ADMIN_URL, name)
        admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


def count(url: str) -> int:
    with psycopg.connect(url) as c:
        return c.execute(
            "SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public' AND c.relkind IN ('r','v')"
        ).fetchone()[0]


def test_up_down_up_cycle(scratch: str) -> None:
    for step in (
        ("upgrade", "head"),
        ("downgrade", "base"),
        ("upgrade", "head"),
        ("downgrade", "base"),
        ("upgrade", "head"),
    ):
        done = alembic(scratch, *step)
        assert done.returncode == 0, f"{step}: {done.stderr[-800:]}"
    assert count(scratch) == 35  # 33 tables + alembic_version + 1 view


def test_downgrade_to_base_leaves_only_the_version_table(scratch: str) -> None:
    assert alembic(scratch, "upgrade", "head").returncode == 0
    assert alembic(scratch, "downgrade", "base").returncode == 0
    assert count(scratch) == 1


def test_downgrade_refused_in_production(scratch: str) -> None:
    assert alembic(scratch, "upgrade", "head").returncode == 0
    done = alembic(scratch, "downgrade", "base", env_extra={"JETED_ENV": "production"})
    # 0002 (grants only) may step down, but the baseline drop must be refused
    assert done.returncode != 0 and "Refusing to drop the schema in production" in done.stderr
    assert count(scratch) == 35  # nothing dropped (the whole run rolls back)


def test_single_head_and_no_branches() -> None:
    done = subprocess.run(
        [sys.executable, "-m", "alembic", "heads"],
        cwd=BACKEND,
        check=False,
        capture_output=True,
        text=True,
        env=dict(os.environ, JETED_MIGRATION_URL="postgresql+psycopg://x@localhost/x"),
    )
    assert done.returncode == 0 and len([ln for ln in done.stdout.splitlines() if "(head)" in ln]) == 1

"""Test fixtures. DB tests need PostgreSQL 16. Each test MODULE gets its own freshly migrated database (isolation).

JETED_TEST_ADMIN_URL   superuser URL (default postgresql://postgres@127.0.0.1:54329/postgres)
JETED_REQUIRE_DB=1     fail (not skip) when the database is unreachable — CI sets this.
"""

from __future__ import annotations

import os
import subprocess
import sys
import uuid
from collections.abc import Iterator
from pathlib import Path

import psycopg
import pytest

os.environ.setdefault("JETED_ENV", "test")
BACKEND = Path(__file__).resolve().parent.parent
ADMIN_URL = os.environ.get("JETED_TEST_ADMIN_URL", "postgresql://postgres@127.0.0.1:54329/postgres")


def _swap_db(url: str, name: str) -> str:
    head, _, _ = url.rpartition("/")
    return f"{head}/{name}"


@pytest.fixture(scope="module")
def db_url() -> Iterator[str]:
    try:
        admin = psycopg.connect(ADMIN_URL, autocommit=True, connect_timeout=3)
    except psycopg.OperationalError as exc:
        if os.environ.get("JETED_REQUIRE_DB") == "1":
            pytest.fail(f"PostgreSQL required but unreachable: {exc}")
        pytest.skip(f"PostgreSQL unreachable ({exc.__class__.__name__}); set JETED_TEST_ADMIN_URL")
    name = "jeted_test_" + uuid.uuid4().hex[:8]
    admin.execute(f'CREATE DATABASE "{name}"')
    url = _swap_db(ADMIN_URL, name)
    env = dict(os.environ, JETED_MIGRATION_URL=url.replace("postgresql://", "postgresql+psycopg://", 1))
    done = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=BACKEND,
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )
    if done.returncode != 0:
        admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        pytest.fail("alembic upgrade failed:\n" + done.stderr[-2000:])
    yield url
    admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
    admin.close()


@pytest.fixture()
def conn(db_url: str) -> Iterator[psycopg.Connection]:
    """A connection whose work is rolled back after each test."""
    c = psycopg.connect(db_url)
    try:
        yield c
    finally:
        c.rollback()
        c.close()


def make_journal(c: psycopg.Connection, code: str = "JETED") -> uuid.UUID:
    return c.execute(
        "INSERT INTO journals (code, name) VALUES (%s, %s) RETURNING id", (code, code + " journal")
    ).fetchone()[0]


def make_user(c: psycopg.Connection, tag: str = "u") -> uuid.UUID:
    return c.execute(
        "INSERT INTO users (email, name, affiliation) VALUES (%s, %s, 'Test University') RETURNING id",
        (f"{tag}-{uuid.uuid4().hex[:8]}@example.org", f"Test {tag}"),
    ).fetchone()[0]


def make_manuscript(
    c: psycopg.Connection, journal: uuid.UUID, submitter: uuid.UUID, state: str = "DRAFT", tracking: str | None = None
) -> uuid.UUID:
    return c.execute(
        "INSERT INTO manuscripts (journal_id, submitter_id, state, tracking_no, title) VALUES (%s,%s,%s::ms_state,%s,'T') RETURNING id",
        (journal, submitter, state, tracking),
    ).fetchone()[0]


# ---------------------------------------------------------------- API fixtures (B1+)
APP_PW = "app-test-password"


def _as_app_url(admin_style: str, dbname: str) -> str:
    from urllib.parse import urlparse

    u = urlparse(admin_style)
    return f"postgresql+psycopg://jeted_app:{APP_PW}@{u.hostname}:{u.port or 5432}/{dbname}"


@pytest.fixture(scope="module")
def app_url(db_url: str) -> str:
    """Connection URL for the least-privilege `jeted_app` role (the way the API really runs)."""
    with psycopg.connect(db_url, autocommit=True) as c:
        c.execute(f"ALTER ROLE jeted_app LOGIN PASSWORD '{APP_PW}'")
        c.execute(
            "INSERT INTO journals (code, name, settings) VALUES ('JETED', 'Journal of Enterprise, Technology and Economic Development', "
            '\'{"automation": {"autoDecide": false}}\') ON CONFLICT DO NOTHING'  # most tests drive a human editor; test_autodecide.py turns the rule on
        )
    return _as_app_url(db_url, db_url.rsplit("/", 1)[1])


@pytest.fixture()
def admin(db_url: str) -> Iterator[psycopg.Connection]:
    """Superuser autocommit connection for arranging/inspecting state outside the API."""
    c = psycopg.connect(db_url, autocommit=True)
    c.execute("DELETE FROM login_throttle")  # IP-keyed throttles must not leak between tests
    try:
        yield c
    finally:
        c.close()

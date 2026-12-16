"""B7a: the database keeps the AI log honest (migration 0009)."""

from __future__ import annotations

import psycopg
import pytest

from tests.conftest import make_journal, make_manuscript, make_user
from tests.test_publication_db import code


def world(c: psycopg.Connection):  # type: ignore[no-untyped-def]
    j = make_journal(c, code("A"))
    u = make_user(c)
    ms = make_manuscript(c, j, u, "SUBMITTED", "X-1")
    return j, u, ms


def ins(c: psycopg.Connection, j, u, ms, *, external=False, data_class="derived", purpose="scope_hint") -> int:  # type: ignore[no-untyped-def]
    return c.execute(
        "INSERT INTO ai_invocations (purpose, model, external, data_class, journal_id, manuscript_id, actor_id) "
        "VALUES (%s, 'm', %s, %s, %s, %s, %s) RETURNING id",
        (purpose, external, data_class, j, ms, u),
    ).fetchone()[0]


def refused(c: psycopg.Connection, sql: str, params: tuple = ()) -> None:  # type: ignore[type-arg]
    with pytest.raises(psycopg.Error), c.transaction():
        c.execute(sql, params)


def test_an_external_call_may_only_carry_identifiers(admin: psycopg.Connection) -> None:
    j, u, ms = world(admin)
    assert ins(admin, j, u, ms, external=True, data_class="identifiers_only", purpose="reference_check")
    assert ins(admin, j, u, ms, external=True, data_class="none", purpose="reference_check")
    for cls in ("derived", "manuscript_text"):
        with pytest.raises(psycopg.errors.CheckViolation), admin.transaction():
            ins(admin, j, u, ms, external=True, data_class=cls)
    with pytest.raises(psycopg.errors.CheckViolation), admin.transaction():
        ins(admin, j, u, ms, data_class="anything-else")
    assert ins(admin, j, u, ms, external=False, data_class="manuscript_text")  # local use of the text is allowed


def test_the_log_is_append_only_except_for_one_human_decision(admin: psycopg.Connection) -> None:
    j, u, ms = world(admin)
    i = ins(admin, j, u, ms)
    refused(admin, "UPDATE ai_invocations SET purpose = 'other' WHERE id = %s", (i,))
    refused(admin, "UPDATE ai_invocations SET external = true, data_class = 'none' WHERE id = %s", (i,))
    refused(admin, "UPDATE ai_invocations SET result = '{}'::jsonb WHERE id = %s", (i,))
    refused(admin, "DELETE FROM ai_invocations WHERE id = %s", (i,))
    refused(admin, "UPDATE ai_invocations SET accepted_by_human = true WHERE id = %s", (i,))  # who decided, and when?
    admin.execute(
        "UPDATE ai_invocations SET accepted_by_human = true, decided_by = %s, decided_at = now() WHERE id = %s", (u, i)
    )
    refused(
        admin,
        "UPDATE ai_invocations SET accepted_by_human = false, decided_by = %s, decided_at = now() WHERE id = %s",
        (u, i),
    )


def test_the_application_role_may_only_touch_the_decision_columns(admin: psycopg.Connection) -> None:
    privs = {
        r[0]
        for r in admin.execute(
            "SELECT column_name FROM information_schema.column_privileges "
            "WHERE table_name = 'ai_invocations' AND grantee = 'jeted_app' AND privilege_type = 'UPDATE'"
        )
    }
    assert privs == {"accepted_by_human", "decided_by", "decided_at"}

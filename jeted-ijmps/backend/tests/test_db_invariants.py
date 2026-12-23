"""Database-level guarantees (PRD audit, immutability, identity firewall, tenant isolation). Needs PostgreSQL 16."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor

import psycopg
import pytest
from psycopg import errors

from tests.conftest import make_journal, make_manuscript, make_user


def audit(c: psycopg.Connection, action: str = "test.action", detail: dict[str, object] | None = None) -> None:
    c.execute(
        "INSERT INTO audit_events (actor_role, action, entity, detail) VALUES ('system', %s, 'test', %s::jsonb)",
        (action, json.dumps(detail or {})),
    )


# ---------- audit chain ----------
def test_audit_chain_links_and_verifies(conn: psycopg.Connection) -> None:
    for i in range(5):
        audit(conn, detail={"i": i})
    rows = conn.execute("SELECT seq, prev_hash, hash FROM audit_events ORDER BY seq").fetchall()
    assert [r[0] for r in rows] == list(range(1, 6))
    assert rows[0][1] == "0" * 64
    assert all(rows[i][1] == rows[i - 1][2] for i in range(1, 5))
    assert conn.execute("SELECT verify_audit_chain()").fetchone()[0] is None


@pytest.mark.parametrize("tz", ["UTC", "Africa/Kigali", "America/Los_Angeles", "Pacific/Kiritimati"])
def test_audit_hash_is_timezone_independent(conn: psycopg.Connection, tz: str) -> None:
    conn.execute("SET TIME ZONE 'UTC'")
    audit(conn)
    audit(conn, detail={"x": 1})
    conn.execute(f"SET TIME ZONE '{tz}'")  # verification under a different session timezone must still pass
    assert conn.execute("SELECT verify_audit_chain()").fetchone()[0] is None


def test_tampering_is_detected_at_the_first_bad_row(conn: psycopg.Connection) -> None:
    for i in range(4):
        audit(conn, detail={"i": i})
    conn.execute(
        "SET LOCAL session_replication_role = replica"
    )  # simulates an attacker with superuser bypassing triggers
    conn.execute("UPDATE audit_events SET detail = '{\"i\": 99}'::jsonb WHERE seq = 3")
    conn.execute("SET LOCAL session_replication_role = origin")
    assert conn.execute("SELECT verify_audit_chain()").fetchone()[0] == 3


def test_deleting_an_audit_row_is_detected(conn: psycopg.Connection) -> None:
    for _ in range(4):
        audit(conn)
    conn.execute("SET LOCAL session_replication_role = replica")
    conn.execute("DELETE FROM audit_events WHERE seq = 2")
    conn.execute("SET LOCAL session_replication_role = origin")
    assert conn.execute("SELECT verify_audit_chain()").fetchone()[0] == 3  # gap detected at the row after the hole


@pytest.mark.parametrize("sql", ["UPDATE audit_events SET action = 'x'", "DELETE FROM audit_events"])
def test_audit_update_and_delete_blocked_even_for_owner(conn: psycopg.Connection, sql: str) -> None:
    audit(conn)
    with pytest.raises(errors.RaiseException, match="append-only"):
        conn.execute(sql)


# ---------- timeline + files + tracking numbers ----------
def test_timeline_is_append_only(conn: psycopg.Connection) -> None:
    j, u = make_journal(conn), make_user(conn)
    m = make_manuscript(conn, j, u)
    conn.execute(
        "INSERT INTO timeline_events (manuscript_id, to_state, actor_role) VALUES (%s,'SUBMITTED','author')", (m,)
    )
    with pytest.raises(errors.RaiseException, match="append-only"):
        conn.execute("UPDATE timeline_events SET note = 'edited'")


def test_file_versions_are_immutable_but_scan_result_can_change(conn: psycopg.Connection) -> None:
    j, u = make_journal(conn), make_user(conn)
    m = make_manuscript(conn, j, u)
    fid = conn.execute(
        "INSERT INTO manuscript_files (manuscript_id, kind, version, original_name, size_bytes, sha256, storage_key, uploaded_by) "
        "VALUES (%s,'manuscript',1,'a.docx',10,%s,'k/1',%s) RETURNING id",
        (m, "a" * 64, u),
    ).fetchone()[0]
    conn.execute("UPDATE manuscript_files SET scan = 'clean' WHERE id = %s", (fid,))
    with pytest.raises(errors.RaiseException, match="immutable"):
        conn.execute("UPDATE manuscript_files SET sha256 = %s WHERE id = %s", ("b" * 64, fid))


def test_files_cannot_be_deleted(conn: psycopg.Connection) -> None:
    j, u = make_journal(conn), make_user(conn)
    m = make_manuscript(conn, j, u)
    conn.execute(
        "INSERT INTO manuscript_files (manuscript_id, kind, version, original_name, size_bytes, sha256, storage_key, uploaded_by) "
        "VALUES (%s,'manuscript',1,'a.docx',10,%s,'k/2',%s)",
        (m, "a" * 64, u),
    )
    with pytest.raises(errors.RaiseException, match="cannot be deleted"):
        conn.execute("DELETE FROM manuscript_files")


def test_tracking_no_is_immutable_and_required_after_draft(conn: psycopg.Connection) -> None:
    j, u = make_journal(conn), make_user(conn)
    m = make_manuscript(conn, j, u, "SUBMITTED", "JETED-2027-00001")
    with pytest.raises(errors.RaiseException, match="immutable"):
        conn.execute("UPDATE manuscripts SET tracking_no = 'JETED-2027-99999' WHERE id = %s", (m,))
    conn.rollback()
    j, u = make_journal(conn), make_user(conn)
    with pytest.raises(errors.CheckViolation):
        make_manuscript(conn, j, u, "SUBMITTED", None)


def test_next_tracking_no_format_and_per_year_sequence(conn: psycopg.Connection) -> None:
    j = make_journal(conn)
    got = [conn.execute("SELECT next_tracking_no(%s, 2027)", (j,)).fetchone()[0] for _ in range(3)]
    assert got == ["JETED-2027-00001", "JETED-2027-00002", "JETED-2027-00003"]
    assert conn.execute("SELECT next_tracking_no(%s, 2028)", (j,)).fetchone()[0] == "JETED-2028-00001"


def test_next_tracking_no_is_unique_under_50_concurrent_connections(db_url: str) -> None:
    with psycopg.connect(db_url, autocommit=True) as setup:
        j = make_journal(setup, "CONC")

    def one(_: int) -> str:
        with psycopg.connect(db_url) as c:  # commit on exit
            return c.execute("SELECT next_tracking_no(%s, 2030)", (j,)).fetchone()[0]

    with ThreadPoolExecutor(max_workers=50) as pool:
        got = list(pool.map(one, range(50)))
    assert len(set(got)) == 50
    assert sorted(int(x.rsplit("-", 1)[1]) for x in got) == list(range(1, 51))


# ---------- identity firewall ----------
def test_author_progress_view_exposes_counts_only(conn: psycopg.Connection) -> None:
    cols = [
        r[0]
        for r in conn.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_name = 'v_author_review_progress'"
        )
    ]
    assert sorted(cols) == [
        "invitations_pending",
        "manuscript_id",
        "reports_received",
        "reviewers_confirmed",
        "submitter_id",
    ]
    assert not any("reviewer_id" in c or "name" in c or "email" in c or "at" == c[-2:] for c in cols)


def test_author_progress_counts(conn: psycopg.Connection) -> None:
    j, author = make_journal(conn), make_user(conn, "author")
    m = make_manuscript(conn, j, author, "IN_REVIEW", "JETED-2027-00007")
    # B4: an assignment is born 'invited' (with an expiry) and then walks the legal edges to its status.
    extra = {
        "accepted": "accepted_at = now(), responded_at = now(), due_at = now() + interval '21 days'",
        "submitted": "submitted_at = now()",
        "declined": "responded_at = now()",
    }
    for status in ("submitted", "accepted", "invited", "declined"):
        aid = conn.execute(
            "INSERT INTO review_assignments (manuscript_id, round, reviewer_id, invite_expires_at) "
            "VALUES (%s,1,%s, now() + interval '5 days') RETURNING id",
            (m, make_user(conn, "rev")),
        ).fetchone()[0]
        path = {"submitted": ["accepted", "submitted"], "accepted": ["accepted"], "declined": ["declined"]}.get(
            status, []
        )
        for step in path:
            conn.execute(
                f"UPDATE review_assignments SET status = %s::review_status, {extra[step]} WHERE id = %s", (step, aid)
            )
    row = conn.execute(
        "SELECT reviewers_confirmed, invitations_pending, reports_received FROM v_author_review_progress WHERE manuscript_id = %s",
        (m,),
    ).fetchone()
    assert row == (2, 1, 1)


# ---------- row-level security + least privilege ----------
def test_rls_isolates_journals_for_the_app_role(conn: psycopg.Connection) -> None:
    a, b, u = make_journal(conn, "AAA"), make_journal(conn, "BBB"), make_user(conn)
    ma, mb = make_manuscript(conn, a, u), make_manuscript(conn, b, u)
    conn.execute("SET LOCAL ROLE jeted_app")
    conn.execute("SELECT set_config('app.journal_id', %s, true)", (str(a),))
    assert {r[0] for r in conn.execute("SELECT id FROM manuscripts")} == {ma}
    conn.execute("SELECT set_config('app.journal_id', %s, true)", (str(b),))
    assert {r[0] for r in conn.execute("SELECT id FROM manuscripts")} == {mb}


def test_app_role_sees_nothing_without_a_journal_context(conn: psycopg.Connection) -> None:
    j, u = make_journal(conn), make_user(conn)
    make_manuscript(conn, j, u)
    conn.execute("SET LOCAL ROLE jeted_app")
    assert conn.execute("SELECT count(*) FROM manuscripts").fetchone()[0] == 0


def test_app_role_can_append_but_not_rewrite_the_audit_trail(conn: psycopg.Connection) -> None:
    conn.execute("SET LOCAL ROLE jeted_app")
    audit(conn)  # INSERT through the chain trigger works for the application role
    assert conn.execute("SELECT verify_audit_chain()").fetchone()[0] is None
    with pytest.raises(errors.InsufficientPrivilege):
        conn.execute("UPDATE audit_events SET action = 'x'")
    conn.rollback()
    conn.execute("SET LOCAL ROLE jeted_app")
    with pytest.raises(errors.InsufficientPrivilege):
        conn.execute("DELETE FROM audit_events")


def test_readonly_role_cannot_write_or_read_review_text(conn: psycopg.Connection) -> None:
    conn.execute("SET LOCAL ROLE jeted_readonly")
    with pytest.raises(errors.InsufficientPrivilege):
        conn.execute("SELECT * FROM review_reports")
    conn.rollback()
    conn.execute("SET LOCAL ROLE jeted_readonly")
    with pytest.raises(errors.InsufficientPrivilege):
        conn.execute("INSERT INTO journals (code, name) VALUES ('ZZZ', 'x')")


# ---------- CHECK constraints ----------
def test_break_glass_requires_a_real_reason(conn: psycopg.Connection) -> None:
    j, admin, author = make_journal(conn), make_user(conn, "admin"), make_user(conn)
    m = make_manuscript(conn, j, author)
    with pytest.raises(errors.CheckViolation):
        conn.execute(
            "INSERT INTO break_glass_access (admin_id, manuscript_id, reason) VALUES (%s,%s,'   short ')", (admin, m)
        )


def test_external_ai_never_receives_manuscript_text(conn: psycopg.Connection) -> None:
    j, u = make_journal(conn), make_user(conn)
    m = make_manuscript(conn, j, u)
    with pytest.raises(errors.CheckViolation):
        conn.execute(
            "INSERT INTO ai_invocations (purpose, model, external, manuscript_id) VALUES ('manuscript_text','x',true,%s)",
            (m,),
        )
    conn.rollback()
    j, u = make_journal(conn), make_user(conn)
    m = make_manuscript(conn, j, u)
    conn.execute(
        "INSERT INTO ai_invocations (purpose, model, external, manuscript_id) VALUES ('keyword_match','local',false,%s)",
        (m,),
    )


def test_review_report_cannot_recommend_desk_reject(conn: psycopg.Connection) -> None:
    j, a, r = make_journal(conn), make_user(conn), make_user(conn, "rev")
    m = make_manuscript(conn, j, a, "IN_REVIEW", "JETED-2027-00009")
    aid = conn.execute(
        "INSERT INTO review_assignments (manuscript_id, round, reviewer_id, invite_expires_at) "
        "VALUES (%s,1,%s, now() + interval '5 days') RETURNING id",
        (m, r),
    ).fetchone()[0]
    with pytest.raises(errors.CheckViolation):
        conn.execute(
            "INSERT INTO review_reports (assignment_id, scores, comments_to_author, recommendation) VALUES (%s,'{}','x','desk_reject')",
            (aid,),
        )


def test_orcid_format_enforced(conn: psycopg.Connection) -> None:
    with pytest.raises(errors.CheckViolation):
        conn.execute("INSERT INTO users (email, name, affiliation, orcid) VALUES ('o@example.org','O','U','1234')")

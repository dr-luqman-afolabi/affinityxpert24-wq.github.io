"""B4 exit criterion, database half: the review rules hold even for code that bypasses the API. Needs PostgreSQL 16.

1. the life of an assignment follows exactly the legal graph, and who/what/when it concerns can never be re-pointed;
2. a submitter, handling editor or listed author can never be made a reviewer;
3. a report is valid, immutable, and exists exactly when its assignment is 'submitted' (judged at commit);
4. random walks over statuses keep model and database in step;
5. the analytics role cannot read free-text reasons or reports.
"""

from __future__ import annotations

import itertools
import uuid
from collections.abc import Iterator

import psycopg
import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

STATUSES = ["invited", "accepted", "declined", "expired", "submitted", "cancelled"]
LEGAL = {
    ("invited", "accepted"),
    ("invited", "declined"),
    ("invited", "expired"),
    ("invited", "cancelled"),
    ("accepted", "submitted"),
    ("accepted", "cancelled"),
}
SCORES = '{"originality": 4, "methodology": 3, "significance": 4, "clarity": 5}'
COMMENT = "A careful report with enough words to satisfy the minimum length rule."


@pytest.fixture()
def db(db_url: str) -> Iterator[psycopg.Connection]:
    c = psycopg.connect(db_url, autocommit=True)
    try:
        yield c
    finally:
        c.close()


def user(db: psycopg.Connection, tag: str = "u", **cols: str) -> uuid.UUID:
    return db.execute(
        "INSERT INTO users (email, name, affiliation, orcid) VALUES (%s,%s,'Somewhere',%s) RETURNING id",
        (f"{tag}-{uuid.uuid4().hex[:10]}@example.org", f"Person {tag}", cols.get("orcid")),
    ).fetchone()[0]  # type: ignore[index]


@pytest.fixture()
def ms(db: psycopg.Connection) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    """(journal, manuscript, submitter) with a handling editor set."""
    j = db.execute(
        "INSERT INTO journals (code, name) VALUES ('JETED', 'JETED') ON CONFLICT (code) DO UPDATE SET name = 'JETED' RETURNING id"
    ).fetchone()[0]  # type: ignore[index]
    submitter, editor = user(db, "sub"), user(db, "ed")
    m = db.execute(
        "INSERT INTO manuscripts (journal_id, submitter_id, handling_editor_id, state, tracking_no) VALUES (%s,%s,%s,'IN_REVIEW',%s) RETURNING id",
        (j, submitter, editor, f"JETED-2026-{uuid.uuid4().int % 99999:05d}"),
    ).fetchone()[0]  # type: ignore[index]
    return j, m, submitter


def new_assignment(db: psycopg.Connection, manuscript: uuid.UUID, reviewer: uuid.UUID | None = None) -> uuid.UUID:
    return db.execute(
        "INSERT INTO review_assignments (manuscript_id, round, reviewer_id, invite_expires_at) "
        "VALUES (%s, 1, %s, now() + interval '5 days') RETURNING id",
        (manuscript, reviewer or user(db, "rv")),
    ).fetchone()[0]  # type: ignore[index]


# state -> the extra columns its CHECK constraints need
EXTRA = {
    "accepted": "accepted_at = now(), responded_at = now(), due_at = now() + interval '21 days'",
    "declined": "responded_at = now()",
    "expired": "responded_at = now()",
    "cancelled": "cancelled_at = now()",
    "submitted": "submitted_at = now()",
}


def move(db: psycopg.Connection, aid: uuid.UUID, to: str) -> None:
    """One UPDATE (plus the report when the target is 'submitted') in one transaction, with everything the constraints need."""
    with db.transaction():
        extra = EXTRA[to]
        if to == "submitted":  # the assignment must carry the accepted columns forward
            extra = "submitted_at = now()"
        db.execute(f"UPDATE review_assignments SET status = %s::review_status, {extra} WHERE id = %s", (to, aid))
        if to == "submitted":
            db.execute(
                "INSERT INTO review_reports (assignment_id, scores, comments_to_author, recommendation) "
                "VALUES (%s, %s::jsonb, %s, 'minor')",
                (aid, SCORES, COMMENT),
            )


def attempt(db: psycopg.Connection, aid: uuid.UUID, to: str) -> None:
    """Try to set a status the way a careless writer would (with its own columns filled in)."""
    if to == "submitted":
        move(db, aid, "submitted")
        return
    sets = ", ".join(["status = %s::review_status"] + ([EXTRA[to]] if to in EXTRA else []))
    db.execute(f"UPDATE review_assignments SET {sets} WHERE id = %s", (to, aid))  # type: ignore[arg-type]


def reach(db: psycopg.Connection, aid: uuid.UUID, status: str) -> None:
    if status == "invited":
        return
    if status == "submitted":
        move(db, aid, "accepted")
    move(db, aid, status)


# ------------------------------------------------------------------ 1. the legal graph
@pytest.mark.parametrize(("old", "new"), [p for p in itertools.product(STATUSES, STATUSES) if p[0] != p[1]])
def test_every_status_pair_is_decided_by_the_database(
    db: psycopg.Connection, ms: tuple[uuid.UUID, uuid.UUID, uuid.UUID], old: str, new: str
) -> None:
    aid = new_assignment(db, ms[1])
    reach(db, aid, old)
    if (old, new) in LEGAL:
        move(db, aid, new)
        assert db.execute("SELECT status::text FROM review_assignments WHERE id = %s", (aid,)).fetchone()[0] == new
    else:
        with pytest.raises(psycopg.errors.CheckViolation):
            attempt(db, aid, new)  # even 'submitted' with a perfectly good report attached
        assert db.execute("SELECT status::text FROM review_assignments WHERE id = %s", (aid,)).fetchone()[0] == old


def test_who_what_and_when_cannot_be_rewritten(
    db: psycopg.Connection, ms: tuple[uuid.UUID, uuid.UUID, uuid.UUID]
) -> None:
    j, m, submitter = ms
    aid = new_assignment(db, m)
    other_ms = db.execute(
        "INSERT INTO manuscripts (journal_id, submitter_id) VALUES (%s,%s) RETURNING id", (j, submitter)
    ).fetchone()[0]  # type: ignore[index]
    for sql, args in (
        ("UPDATE review_assignments SET reviewer_id = %s WHERE id = %s", (user(db), aid)),
        ("UPDATE review_assignments SET manuscript_id = %s WHERE id = %s", (other_ms, aid)),
        ("UPDATE review_assignments SET round = 9 WHERE id = %s", (aid,)),
        ("UPDATE review_assignments SET invited_at = now() - interval '9 days' WHERE id = %s", (aid,)),
        ("UPDATE review_assignments SET invited_by = %s WHERE id = %s", (user(db), aid)),
    ):
        with pytest.raises(psycopg.errors.CheckViolation):
            db.execute(sql, args)  # type: ignore[arg-type]


# ------------------------------------------------------------------ 2. who may review
def test_assignments_start_invited_and_never_for_the_manuscripts_own_people(
    db: psycopg.Connection, ms: tuple[uuid.UUID, uuid.UUID, uuid.UUID]
) -> None:
    _j, m, submitter = ms
    editor = db.execute("SELECT handling_editor_id FROM manuscripts WHERE id = %s", (m,)).fetchone()[0]  # type: ignore[index]
    with pytest.raises(psycopg.errors.CheckViolation):
        db.execute(
            "INSERT INTO review_assignments (manuscript_id, round, reviewer_id, status, accepted_at, due_at) "
            "VALUES (%s,1,%s,'accepted', now(), now())",
            (m, user(db)),
        )
    for who in (submitter, editor):
        with pytest.raises(psycopg.errors.CheckViolation):
            new_assignment(db, m, who)
    by_email, by_orcid = user(db, "mail"), user(db, "orc", orcid="0000-0002-1825-0097")
    email = db.execute("SELECT email::text FROM users WHERE id = %s", (by_email,)).fetchone()[0]  # type: ignore[index]
    db.execute(
        "INSERT INTO manuscript_authors (manuscript_id, position, name, affiliation, email, orcid) VALUES (%s,1,'A One','X',%s,NULL), (%s,2,'B Two','Y',NULL,'0000-0002-1825-0097')",
        (m, email.upper(), m),
    )
    for who in (by_email, by_orcid):  # matched by email (any case) and by ORCID
        with pytest.raises(psycopg.errors.CheckViolation):
            new_assignment(db, m, who)
    assert new_assignment(db, m)  # an unrelated person is fine


# ------------------------------------------------------------------ 3. reports
def accepted(db: psycopg.Connection, m: uuid.UUID) -> uuid.UUID:
    aid = new_assignment(db, m)
    move(db, aid, "accepted")
    return aid


def test_report_shape_is_checked_by_the_database(
    db: psycopg.Connection, ms: tuple[uuid.UUID, uuid.UUID, uuid.UUID]
) -> None:
    bad_scores = [
        '{"originality": 4, "methodology": 3, "significance": 4}',
        '{"originality": 6, "methodology": 3, "significance": 4, "clarity": 5}',
        '{"originality": 0, "methodology": 3, "significance": 4, "clarity": 5}',
        '{"originality": 4.5, "methodology": 3, "significance": 4, "clarity": 5}',
        '{"originality": "4", "methodology": 3, "significance": 4, "clarity": 5}',
        '{"originality": 4, "methodology": 3, "significance": 4, "clarity": 5, "extra": 1}',
        "[1, 2, 3, 4]",
        "{}",
    ]
    for s in bad_scores:
        aid = accepted(db, ms[1])
        with pytest.raises(psycopg.errors.CheckViolation), db.transaction():
            db.execute("UPDATE review_assignments SET status = 'submitted', submitted_at = now() WHERE id = %s", (aid,))
            db.execute(
                "INSERT INTO review_reports (assignment_id, scores, comments_to_author, recommendation) VALUES (%s,%s::jsonb,%s,'minor')",
                (aid, s, COMMENT),
            )
    for comment, rec in (("too short", "minor"), (COMMENT, "desk_reject")):
        aid = accepted(db, ms[1])
        with pytest.raises((psycopg.errors.CheckViolation, psycopg.errors.InvalidTextRepresentation)), db.transaction():
            db.execute("UPDATE review_assignments SET status = 'submitted', submitted_at = now() WHERE id = %s", (aid,))
            db.execute(
                "INSERT INTO review_reports (assignment_id, scores, comments_to_author, recommendation) VALUES (%s,%s::jsonb,%s,%s::decision_type)",
                (aid, SCORES, comment, rec),
            )


def test_a_report_is_immutable(db: psycopg.Connection, ms: tuple[uuid.UUID, uuid.UUID, uuid.UUID]) -> None:
    aid = accepted(db, ms[1])
    move(db, aid, "submitted")
    for sql in (
        "UPDATE review_reports SET comments_to_author = comments_to_author || ' (edited)' WHERE assignment_id = %s",
        "UPDATE review_reports SET recommendation = 'accept' WHERE assignment_id = %s",
        "DELETE FROM review_reports WHERE assignment_id = %s",
    ):
        with pytest.raises(psycopg.Error, match="immutable|append-only"):
            db.execute(sql, (aid,))  # type: ignore[arg-type]


def test_submitted_and_report_exist_together_judged_at_commit(
    db: psycopg.Connection, ms: tuple[uuid.UUID, uuid.UUID, uuid.UUID]
) -> None:
    aid = accepted(db, ms[1])
    with pytest.raises(psycopg.errors.CheckViolation, match="no report"), db.transaction():  # submitted, no report
        db.execute("UPDATE review_assignments SET status = 'submitted', submitted_at = now() WHERE id = %s", (aid,))
    assert db.execute("SELECT status::text FROM review_assignments WHERE id = %s", (aid,)).fetchone()[0] == "accepted"
    with (
        pytest.raises(psycopg.errors.CheckViolation, match="only exist for a submitted"),
        db.transaction(),
    ):  # report, not submitted
        db.execute(
            "INSERT INTO review_reports (assignment_id, scores, comments_to_author, recommendation) VALUES (%s,%s::jsonb,%s,'minor')",
            (aid, SCORES, COMMENT),
        )
    assert db.execute("SELECT count(*) FROM review_reports WHERE assignment_id = %s", (aid,)).fetchone()[0] == 0
    move(db, aid, "submitted")  # both together: fine
    assert db.execute("SELECT count(*) FROM review_reports WHERE assignment_id = %s", (aid,)).fetchone()[0] == 1


def test_a_token_belongs_to_exactly_one_assignment(
    db: psycopg.Connection, ms: tuple[uuid.UUID, uuid.UUID, uuid.UUID]
) -> None:
    aid, uid = new_assignment(db, ms[1]), user(db)
    with pytest.raises(psycopg.errors.CheckViolation):
        db.execute(
            "INSERT INTO email_tokens (token_hash, user_id, purpose, expires_at) VALUES (%s,%s,'review_invite', now() + interval '1 day')",
            (b"a" * 32, uid),
        )
    with pytest.raises(psycopg.errors.CheckViolation):
        db.execute(
            "INSERT INTO email_tokens (token_hash, user_id, purpose, expires_at, assignment_id) VALUES (%s,%s,'verify_email', now() + interval '1 day', %s)",
            (b"b" * 32, uid, aid),
        )
    db.execute(
        "INSERT INTO email_tokens (token_hash, user_id, purpose, expires_at, assignment_id) VALUES (%s,%s,'review_invite', now() + interval '1 day', %s)",
        (b"c" * 32, uid, aid),
    )


# ------------------------------------------------------------------ 4. random walks
@settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(steps=st.lists(st.sampled_from(STATUSES), min_size=1, max_size=12))
def test_random_status_walks_follow_the_graph(
    db: psycopg.Connection, ms: tuple[uuid.UUID, uuid.UUID, uuid.UUID], steps: list[str]
) -> None:
    aid = new_assignment(db, ms[1])
    model = "invited"
    for to in steps:
        if to == model:
            continue
        if (model, to) in LEGAL:
            move(db, aid, to)
            model = to
        else:
            with pytest.raises(psycopg.errors.CheckViolation):
                attempt(db, aid, to)
        assert db.execute("SELECT status::text FROM review_assignments WHERE id = %s", (aid,)).fetchone()[0] == model
    has_report = db.execute("SELECT count(*) FROM review_reports WHERE assignment_id = %s", (aid,)).fetchone()[0]
    assert has_report == (1 if model == "submitted" else 0)


# ------------------------------------------------------------------ 5. the analytics role
def test_the_analytics_role_sees_process_data_but_no_free_text(
    db: psycopg.Connection, ms: tuple[uuid.UUID, uuid.UUID, uuid.UUID]
) -> None:
    aid = accepted(db, ms[1])
    move(db, aid, "submitted")
    with db.transaction():
        db.execute("SET LOCAL ROLE jeted_readonly")
        assert db.execute(
            "SELECT status::text, due_at IS NOT NULL FROM review_assignments WHERE id = %s", (aid,)
        ).fetchone() == ("submitted", True)
        for sql in (
            "SELECT decline_reason FROM review_assignments",
            "SELECT cancel_reason FROM review_assignments",
            "SELECT * FROM review_assignments",
            "SELECT comments_to_editor FROM review_reports",
            "SELECT count(*) FROM review_reports",
        ):
            with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
                db.execute(sql)  # type: ignore[arg-type]

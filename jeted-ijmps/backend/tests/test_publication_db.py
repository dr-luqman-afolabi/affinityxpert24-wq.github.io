"""B6: the database refuses to publish what was not approved, and freezes what was published (migration 0008)."""

from __future__ import annotations

import json
import uuid

import psycopg
import pytest
from psycopg.types.json import Jsonb

from tests.conftest import make_journal, make_manuscript, make_user

META = {
    "title": "T",
    "abstract": "A",
    "keywords": ["k"],
    "authors": [{"name": "A B", "affiliation": "U", "orcid": None}],
}


def code(prefix: str) -> str:
    """Journal codes are 2-8 capital letters."""
    return prefix + "".join(chr(65 + int(ch, 16) % 26) for ch in uuid.uuid4().hex[:5])


def add_file(
    c: psycopg.Connection, ms: uuid.UUID, kind: str, version: int, user: uuid.UUID, scan: str = "clean"
) -> uuid.UUID:
    return c.execute(
        "INSERT INTO manuscript_files (manuscript_id, kind, version, original_name, size_bytes, sha256, storage_key, scan, uploaded_by) "
        "VALUES (%s, %s::file_kind, %s, 'g', 10, repeat('a', 64), %s, %s::scan_status, %s) RETURNING id",
        (ms, kind, version, f"k/{uuid.uuid4()}", scan, user),
    ).fetchone()[0]


class World:
    """A journal with a PUBLISHED manuscript, its production record (proofs approved) and an issue in preparation."""

    def __init__(self, c: psycopg.Connection) -> None:
        self.c = c
        self.j = make_journal(c, code("T"))
        self.u = make_user(c)
        self.ms = make_manuscript(c, self.j, self.u, "PUBLISHED", f"X-{uuid.uuid4().hex[:6]}")
        self.pdf = add_file(c, self.ms, "galley_pdf", 1, self.u)
        c.execute(
            "INSERT INTO production_records (manuscript_id, proofs_sent_at, proofs_file_id, approved_at, approved_by, approved_file_id) "
            "VALUES (%s, now(), %s, now(), %s, %s)",
            (self.ms, self.pdf, self.u, self.pdf),
        )
        self.issue = c.execute(
            "INSERT INTO issues (journal_id, volume, number, year) VALUES (%s, 1, 1, 2027) RETURNING id", (self.j,)
        ).fetchone()[0]

    def article(self, **o: object) -> uuid.UUID:
        a = {
            "manuscript_id": self.ms,
            "issue_id": self.issue,
            "journal_id": self.j,
            "article_no": 1,
            "galley_pdf_file_id": self.pdf,
            "galley_xml_file_id": None,
        }
        a.update(o)
        return self.c.execute(
            "INSERT INTO articles (manuscript_id, issue_id, journal_id, article_no, metadata, galley_pdf_file_id, galley_xml_file_id) "
            "VALUES (%(manuscript_id)s, %(issue_id)s, %(journal_id)s, %(article_no)s, %(m)s, %(galley_pdf_file_id)s, %(galley_xml_file_id)s) RETURNING id",
            {**a, "m": Jsonb(META)},
        ).fetchone()[0]


@pytest.fixture()
def w(conn: psycopg.Connection) -> World:
    return World(conn)


def refused(conn: psycopg.Connection, sql: str, args: tuple[object, ...] = (), match: str = "") -> None:
    conn.execute("SAVEPOINT s")
    with pytest.raises(psycopg.errors.DatabaseError, match=match or None):
        conn.execute(sql, args)
    conn.execute("ROLLBACK TO s")


# ------------------------------------------------------------------ articles can only be created properly
def test_a_valid_article_is_accepted(w: World) -> None:
    assert w.article()


def test_an_article_for_a_manuscript_that_is_not_published_is_refused(conn: psycopg.Connection, w: World) -> None:
    ms2 = make_manuscript(conn, w.j, w.u, "SCHEDULED", "X-2")
    f = add_file(conn, ms2, "galley_pdf", 1, w.u)
    conn.execute(
        "INSERT INTO production_records (manuscript_id, proofs_sent_at, proofs_file_id, approved_at, approved_by, approved_file_id) VALUES (%s, now(), %s, now(), %s, %s)",
        (ms2, f, w.u, f),
    )
    with pytest.raises(psycopg.errors.CheckViolation, match="PUBLISHED manuscript"):
        w.article(manuscript_id=ms2, galley_pdf_file_id=f)


def test_the_galley_must_be_the_one_the_author_approved(conn: psycopg.Connection, w: World) -> None:
    other = add_file(conn, w.ms, "galley_pdf", 2, w.u)
    with pytest.raises(psycopg.errors.CheckViolation, match="author approved|newer galley"):
        w.article(galley_pdf_file_id=other)


def test_a_newer_clean_galley_than_the_approved_one_blocks_the_article(conn: psycopg.Connection, w: World) -> None:
    add_file(conn, w.ms, "galley_pdf", 2, w.u)  # production uploaded a correction after the author approved version 1
    with pytest.raises(psycopg.errors.CheckViolation, match="newer galley"):
        w.article()


def test_an_unscanned_or_infected_galley_cannot_be_published(conn: psycopg.Connection, w: World) -> None:
    conn.execute("ALTER TABLE manuscript_files DISABLE TRIGGER files_guard")
    conn.execute("UPDATE manuscript_files SET scan = 'pending' WHERE id = %s", (w.pdf,))
    with pytest.raises(psycopg.errors.CheckViolation, match="clean PDF galley"):
        w.article()


def test_an_approval_without_proofs_or_for_a_different_file_cannot_exist(conn: psycopg.Connection, w: World) -> None:
    ms2 = make_manuscript(conn, w.j, w.u, "PROOFING", "X-3")
    a, b = add_file(conn, ms2, "galley_pdf", 1, w.u), add_file(conn, ms2, "galley_pdf", 2, w.u)
    refused(
        conn,
        "INSERT INTO production_records (manuscript_id, approved_at, approved_by, approved_file_id) VALUES (%s, now(), %s, %s)",
        (ms2, w.u, a),
    )
    refused(
        conn,
        "INSERT INTO production_records (manuscript_id, proofs_sent_at, proofs_file_id, approved_at, approved_by, approved_file_id) VALUES (%s, now(), %s, now(), %s, %s)",
        (ms2, a, w.u, b),
    )


def test_an_xml_galley_must_be_an_xml_galley_of_the_same_manuscript(conn: psycopg.Connection, w: World) -> None:
    pdf2 = add_file(conn, w.ms, "galley_pdf", 0, w.u)  # a PDF is not an XML galley
    with pytest.raises(psycopg.errors.CheckViolation, match="XML galley"):
        w.article(galley_xml_file_id=pdf2)


def test_an_issue_that_is_not_in_preparation_or_belongs_to_another_journal_is_refused(
    conn: psycopg.Connection, w: World
) -> None:
    other_j = make_journal(conn, code("O"))
    foreign = conn.execute(
        "INSERT INTO issues (journal_id, volume, number, year) VALUES (%s, 1, 1, 2027) RETURNING id", (other_j,)
    ).fetchone()[0]
    conn.execute("SAVEPOINT s")
    with pytest.raises(psycopg.errors.CheckViolation, match="different journals"):
        w.article(issue_id=foreign)
    conn.execute("ROLLBACK TO s")
    a = w.article()
    conn.execute("UPDATE issues SET status = 'published', published_at = now() WHERE id = %s", (w.issue,))
    ms2 = make_manuscript(conn, w.j, w.u, "PUBLISHED", "X-4")
    f = add_file(conn, ms2, "galley_pdf", 1, w.u)
    conn.execute(
        "INSERT INTO production_records (manuscript_id, proofs_sent_at, proofs_file_id, approved_at, approved_by, approved_file_id) VALUES (%s, now(), %s, now(), %s, %s)",
        (ms2, f, w.u, f),
    )
    with pytest.raises(psycopg.errors.CheckViolation, match="in preparation"):
        w.article(manuscript_id=ms2, galley_pdf_file_id=f, article_no=2)
    assert a


def test_one_article_per_manuscript_and_per_slot(conn: psycopg.Connection, w: World) -> None:
    w.article()
    refused(
        conn,
        "INSERT INTO articles (manuscript_id, issue_id, journal_id, article_no, metadata, galley_pdf_file_id) VALUES (%s,%s,%s,2,%s,%s)",
        (w.ms, w.issue, w.j, Jsonb(META), w.pdf),
    )


def test_metadata_must_be_complete(conn: psycopg.Connection, w: World) -> None:
    for bad in ({"title": "T"}, {**META, "authors": []}, {**META, "authors": "x"}):
        refused(
            conn,
            "INSERT INTO articles (manuscript_id, issue_id, journal_id, article_no, metadata, galley_pdf_file_id) VALUES (%s,%s,%s,1,%s,%s)",
            (w.ms, w.issue, w.j, Jsonb(bad), w.pdf),
        )


# ------------------------------------------------------------------ the record is frozen
def test_the_published_record_is_immutable(conn: psycopg.Connection, w: World) -> None:
    a = w.article()
    for col, val in (
        ("metadata", json.dumps({**META, "title": "Changed"})),
        ("article_no", "9"),
        ("license", "'CC0-1.0'"),
        ("published_at", "now() + interval '1 day'"),
    ):
        v = f"CAST('{val}' AS jsonb)" if col == "metadata" else val
        refused(conn, f"UPDATE articles SET {col} = {v} WHERE id = %s", (a,), "immutable")
    refused(conn, "DELETE FROM articles WHERE id = %s", (a,), "cannot be deleted")
    conn.execute("UPDATE articles SET pages = '1-10' WHERE id = %s", (a,))  # page numbers are allowed to be added


def test_a_doi_is_set_once_and_never_changes(conn: psycopg.Connection, w: World) -> None:
    a = w.article()
    conn.execute("UPDATE articles SET doi = '10.99999/x.1' WHERE id = %s", (a,))
    refused(conn, "UPDATE articles SET doi = '10.99999/x.2' WHERE id = %s", (a,), "never changes")
    refused(conn, "UPDATE articles SET doi = NULL WHERE id = %s", (a,), "never changes")
    refused(conn, "UPDATE articles SET pages = 'ii' WHERE id = %s", (a,))
    other = make_manuscript(conn, w.j, w.u, "PUBLISHED", "X-5")
    f = add_file(conn, other, "galley_pdf", 1, w.u)
    conn.execute(
        "INSERT INTO production_records (manuscript_id, proofs_sent_at, proofs_file_id, approved_at, approved_by, approved_file_id) VALUES (%s, now(), %s, now(), %s, %s)",
        (other, f, w.u, f),
    )
    b = w.article(manuscript_id=other, galley_pdf_file_id=f, article_no=2)
    refused(conn, "UPDATE articles SET doi = '10.99999/x.1' WHERE id = %s", (b,), "duplicate key|unique")
    refused(conn, "UPDATE articles SET doi = 'not a doi' WHERE id = %s", (b,))


def test_a_retraction_cannot_be_undone(conn: psycopg.Connection, w: World) -> None:
    a = w.article()
    refused(conn, "UPDATE articles SET retracted_at = now() WHERE id = %s", (a,))  # a notice is required
    conn.execute(
        "UPDATE articles SET retracted_at = now(), retraction_notice = 'Retracted: duplicate publication.' WHERE id = %s",
        (a,),
    )
    refused(conn, "UPDATE articles SET retracted_at = NULL, retraction_notice = NULL WHERE id = %s", (a,), "retraction")


def test_updated_at_is_set_by_the_database_not_by_the_caller(conn: psycopg.Connection, w: World) -> None:
    a = w.article()
    conn.execute("UPDATE articles SET pages = '3-9', updated_at = '2001-01-01' WHERE id = %s", (a,))
    assert conn.execute("SELECT updated_at = now() FROM articles WHERE id = %s", (a,)).fetchone()[
        0
    ]  # OAI-PMH datestamps cannot be back-dated


# ------------------------------------------------------------------ issues
def test_issue_rules(conn: psycopg.Connection, w: World) -> None:
    refused(
        conn,
        "UPDATE issues SET status = 'published', published_at = now() WHERE id = %s",
        (w.issue,),
        "without articles",
    )
    refused(conn, "UPDATE issues SET status = 'published' WHERE id = %s", (w.issue,))  # a published issue has a date
    refused(conn, "INSERT INTO issues (journal_id, volume, number, year) VALUES (%s, 0, 1, 2027)", (w.j,))
    refused(conn, "DELETE FROM issues WHERE id = %s", (w.issue,), "cannot be deleted")
    w.article()
    conn.execute("UPDATE issues SET status = 'published', published_at = now() WHERE id = %s", (w.issue,))
    refused(
        conn, "UPDATE issues SET status = 'in_preparation', published_at = NULL WHERE id = %s", (w.issue,), "reopened"
    )
    refused(conn, "UPDATE issues SET volume = 2 WHERE id = %s", (w.issue,), "cannot be changed")


# ------------------------------------------------------------------ the state machine and production
def test_proofing_needs_proofs_and_scheduling_needs_an_approved_clean_galley(conn: psycopg.Connection) -> None:
    j, u = make_journal(conn, code("S")), make_user(conn)
    ms = make_manuscript(conn, j, u, "ACCEPTED", "S-1")
    conn.execute("UPDATE manuscripts SET state = 'IN_PRODUCTION' WHERE id = %s", (ms,))
    assert (
        conn.execute("SELECT count(*) FROM production_records WHERE manuscript_id = %s", (ms,)).fetchone()[0] == 1
    )  # created by the database
    refused(conn, "UPDATE manuscripts SET state = 'PROOFING' WHERE id = %s", (ms,), "without a galley")
    f = add_file(conn, ms, "galley_pdf", 1, u)
    conn.execute(
        "UPDATE production_records SET proofs_file_id = %s, proofs_sent_at = now() WHERE manuscript_id = %s", (f, ms)
    )
    conn.execute("UPDATE manuscripts SET state = 'PROOFING' WHERE id = %s", (ms,))
    refused(conn, "UPDATE manuscripts SET state = 'SCHEDULED' WHERE id = %s", (ms,), "before the author approved")
    conn.execute(
        "UPDATE production_records SET approved_at = now(), approved_by = %s, approved_file_id = %s WHERE manuscript_id = %s",
        (u, f, ms),
    )
    conn.execute("UPDATE manuscripts SET state = 'SCHEDULED' WHERE id = %s", (ms,))


def test_a_published_manuscript_must_have_its_article_by_commit(conn: psycopg.Connection, w: World) -> None:
    ms = make_manuscript(conn, w.j, w.u, "SCHEDULED", "X-7")
    conn.execute(
        "INSERT INTO timeline_events (manuscript_id, from_state, to_state, actor_role) VALUES (%s, 'SCHEDULED', 'PUBLISHED', 'system')",
        (ms,),
    )
    conn.execute(
        "INSERT INTO audit_events (actor_role, action, entity, journal_id) VALUES ('system', 'state.transition', %s, %s)",
        (f"manuscript:{ms}", w.j),
    )
    conn.execute("UPDATE manuscripts SET state = 'PUBLISHED' WHERE id = %s", (ms,))
    with pytest.raises(psycopg.errors.CheckViolation, match="no article record"):
        conn.execute("SET CONSTRAINTS published_has_article IMMEDIATE")


# ------------------------------------------------------------------ deposits and privileges
def test_a_generated_deposit_is_frozen_and_unique(conn: psycopg.Connection, w: World) -> None:
    a = w.article()
    d = conn.execute(
        "INSERT INTO doi_deposits (article_id, deposit_xml, xml_sha256) VALUES (%s, '<x/>', repeat('b', 64)) RETURNING id",
        (a,),
    ).fetchone()[0]
    conn.execute("UPDATE doi_deposits SET status = 'succeeded', response = 'ok' WHERE id = %s", (d,))
    refused(conn, "UPDATE doi_deposits SET deposit_xml = '<y/>' WHERE id = %s", (d,), "immutable")
    refused(conn, "DELETE FROM doi_deposits WHERE id = %s", (d,), "cannot be deleted")
    refused(conn, "UPDATE doi_deposits SET status = 'weird' WHERE id = %s", (d,))
    refused(
        conn,
        "INSERT INTO doi_deposits (article_id, deposit_xml, xml_sha256) VALUES (%s, '<x/>', repeat('b', 64))",
        (a,),
    )


def test_the_application_role_cannot_delete_the_published_record(app_url: str, db_url: str) -> None:
    url = app_url.replace("postgresql+psycopg://", "postgresql://", 1)
    with psycopg.connect(url, autocommit=True) as c:
        for table in ("articles", "issues", "doi_deposits", "production_records"):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                c.execute(f"DELETE FROM {table}")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("TRUNCATE articles")

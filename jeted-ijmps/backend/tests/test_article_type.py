"""Article type: chosen on the form from the journal's own list, required to submit, kept in the published record, counted by the dashboard."""

from __future__ import annotations

import psycopg
import pytest

from app.policy import get_policy
from tests.prodhelpers import GOOD_PUB, approve, new_issue, reset_publication, send_proofs, to_production
from tests.reviewhelpers import anon, app, author, eic, scanner, storage  # noqa: F401
from tests.subhelpers import Actor, fill_draft


def test_the_list_has_eleven_types_and_marks_which_are_research() -> None:
    types = get_policy().article_types
    assert len(types) == 11
    assert all(
        types[k]
        for k in (
            "research-article",
            "review-article",
            "policy-paper",
            "conceptual-paper",
            "case-study",
            "research-note",
            "data-paper",
        )
    )
    assert not any(types[k] for k in ("policy-brief", "invited-perspective", "book-review", "editorial"))


def test_the_form_can_read_the_list_from_meta(app) -> None:
    meta = anon(app).get("/api/v1/meta").json()["submission"]["article_types"]
    assert {t["key"] for t in meta} == set(get_policy().article_types)
    assert next(t for t in meta if t["key"] == "book-review")["research"] is False


def test_an_article_type_is_saved_and_a_made_up_one_is_refused(author: Actor) -> None:
    ms = author.new_draft()
    assert author.patch(f"/manuscripts/{ms}", json={"article_type": "case-study"}).status_code == 200
    assert author.get(f"/manuscripts/{ms}").json()["article_type"] == "case-study"
    for bad in ("blog-post", "Case Study", "case_study", "x" * 41):
        assert author.patch(f"/manuscripts/{ms}", json={"article_type": bad}).status_code == 422, bad
    assert author.get(f"/manuscripts/{ms}").json()["article_type"] == "case-study"  # failed saves changed nothing
    assert author.patch(f"/manuscripts/{ms}", json={"article_type": ""}).status_code == 200
    assert author.get(f"/manuscripts/{ms}").json()["article_type"] is None


def test_submission_needs_an_article_type(author: Actor) -> None:
    ms = author.new_draft()
    fill_draft(author, ms)
    author.patch(f"/manuscripts/{ms}", json={"article_type": ""})
    probs = {p["field"]: p["message"] for p in author.post(f"/manuscripts/{ms}/submit").json()["problems"]}
    assert "article_type" in probs
    author.patch(f"/manuscripts/{ms}", json={"article_type": "data-paper"})
    assert author.post(f"/manuscripts/{ms}/submit").status_code == 200


def test_the_database_refuses_a_malformed_key_whatever_the_route(admin: psycopg.Connection, author: Actor) -> None:
    ms = author.new_draft()
    for bad in ("Case-Study", "case study", "-x", "x-", "x--y", "1"):
        with pytest.raises(psycopg.errors.CheckViolation):
            admin.execute("UPDATE manuscripts SET article_type = %s WHERE id = %s", (bad, ms))
        admin.rollback()


def published(app, admin, author, eic, article_type: str) -> str:
    reset_publication(admin, publication=GOOD_PUB)
    new_issue(eic, 7, 1, 2027)
    ms, editor = to_production(app, admin, author, eic)
    admin.execute("UPDATE manuscripts SET article_type = %s WHERE id = %s", (article_type, ms))
    approve(author, ms, send_proofs(editor, ms))
    return str(admin.execute("SELECT id FROM articles WHERE manuscript_id = %s", (ms,)).fetchone()[0])


def test_the_published_record_and_page_carry_the_type(app, admin, author, eic) -> None:
    art = published(app, admin, author, eic, "case-study")
    md = admin.execute("SELECT metadata FROM articles WHERE id = %s", (art,)).fetchone()[0]
    assert md["article_type"] == "case-study"
    card = anon(app).get(f"/api/v1/public/articles/{art}").json()
    assert card["article_type"] == {"key": "case-study", "name": "Case study", "research": True}
    page = anon(app).get(f"/api/v1/public/articles/{art}/html").text
    assert "<dt>Article type</dt><dd>Case study</dd>" in page and "not research content" not in page


def test_non_research_content_is_labelled_as_such(app, admin, author, eic) -> None:
    art = published(app, admin, author, eic, "book-review")
    card = anon(app).get(f"/api/v1/public/articles/{art}").json()
    assert card["article_type"]["research"] is False
    assert "Book review (not research content)" in anon(app).get(f"/api/v1/public/articles/{art}/html").text


def test_a_paper_with_no_recorded_type_reads_as_untyped(app, admin, author, eic) -> None:
    art = published(app, admin, author, eic, "case-study")
    admin.execute("SET session_replication_role = replica")
    admin.execute("UPDATE articles SET metadata = metadata - 'article_type' WHERE id = %s", (art,))
    admin.execute("SET session_replication_role = DEFAULT")
    assert anon(app).get(f"/api/v1/public/articles/{art}").json()["article_type"] is None
    assert "Article type" not in anon(app).get(f"/api/v1/public/articles/{art}/html").text


def test_the_doaj_track_record_counts_research_articles_only(app, admin, author, eic) -> None:
    def track() -> str:
        rep = eic.get("/admin/indexing").json()
        doaj = next(i for i in rep["indexes"] if i["id"] == "doaj")
        return next(c for c in doaj["criteria"] if c["id"] == "track_record")["status"]

    reset_publication(admin, publication=GOOD_PUB)
    assert track() == "unknown"  # nothing published: cannot say
    published(app, admin, author, eic, "case-study")
    rep = eic.get("/admin/indexing").json()
    assert rep["facts"]["research_articles"] == 1 and track() == "not_met"  # published today, one article
    # the same article reclassified as a book review no longer counts
    admin.execute("SET session_replication_role = replica")
    admin.execute("UPDATE articles SET metadata = jsonb_set(metadata, '{article_type}', '\"book-review\"')")
    admin.execute("SET session_replication_role = DEFAULT")
    assert eic.get("/admin/indexing").json()["facts"]["research_articles"] == 0
    # a long record meets the other half of the rule (more than a year of publishing)
    admin.execute("SET session_replication_role = replica")
    admin.execute("UPDATE articles SET published_at = now() - interval '14 months'")
    admin.execute("SET session_replication_role = DEFAULT")
    assert track() == "met"


def test_the_track_record_rule_boundaries() -> None:
    from datetime import UTC, datetime, timedelta

    from app.indexing import track_record

    now = datetime(2027, 6, 1, tzinfo=UTC)
    assert track_record(0, None, now) is None
    assert track_record(9, now - timedelta(days=30), now) is False
    assert track_record(10, now - timedelta(days=30), now) is True  # ten research articles is enough
    assert track_record(0, now - timedelta(days=365), now) is False  # twelve months exactly is not "more than a year"
    assert track_record(0, now - timedelta(days=400), now) is True

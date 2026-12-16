"""Author country and ROR id: validated on the way in, kept in the frozen record, shown publicly, measured on the dashboard."""

from __future__ import annotations

from pathlib import Path

import psycopg
import pytest

from app import ror
from app.policy import get_policy
from app.pubmeta import crossref, landing
from tests.prodhelpers import (
    GOOD_PUB,
    approve,
    new_issue,
    reset_publication,
    send_proofs,
    to_production,
)
from tests.reviewhelpers import anon, app, author, eic, scanner, storage  # noqa: F401
from tests.subhelpers import Actor, fill_draft
from tests.test_pubmeta import make

# Published ROR ids, used only to check the arithmetic (this system never contacts the registry).
KNOWN = ["03vek6s52", "042nb2s44", "052gg0110", "00f54p054", "013meh722", "00286hs46", "01an7q238", "02mhbdp94"]


# ------------------------------------------------------------------ ROR ids (no database)
@pytest.mark.parametrize("rid", KNOWN)
def test_published_ror_ids_pass_the_check_digits(rid: str) -> None:
    assert ror.normalise(rid) == rid


@pytest.mark.parametrize(
    "typed",
    [
        "https://ror.org/03vek6s52",
        "http://ror.org/03vek6s52",
        "ror.org/03vek6s52/",
        "  03VEK6S52 ",
        "https://www.ror.org/03vek6s52",
    ],
)
def test_ror_address_forms_reduce_to_the_bare_id(typed: str) -> None:
    assert ror.normalise(typed) == "03vek6s52"
    assert ror.url("03vek6s52") == "https://ror.org/03vek6s52"


@pytest.mark.parametrize(
    "typed",
    [
        "03vek6s53",  # last check digit changed
        "03vek6s62",  # one letter changed in the body
        "13vek6s52",  # must start with 0
        "03vek6s5",  # too short
        "03vek6s520",  # too long
        "03vekis52",  # i is not in the alphabet
        "03vek6s5x",  # check digits are digits
        "",
        "hello",
        "https://example.org/03vek6s52",
    ],
)
def test_malformed_or_mistyped_ror_ids_are_refused(typed: str) -> None:
    assert ror.normalise(typed) is None


def test_every_single_digit_slip_in_a_known_id_is_caught() -> None:
    """The check digits exist to catch typing slips; prove they do for every one-character change to every known id."""
    alphabet = "0123456789abcdefghjkmnpqrstvwxyz"
    for rid in KNOWN:
        for i in range(1, 9):
            for ch in alphabet if i < 7 else "0123456789":
                if ch != rid[i]:
                    assert ror.normalise(rid[:i] + ch + rid[i + 1 :]) is None, (rid, i, ch)


def test_the_country_list_is_iso_with_kosovo_and_the_home_country_is_in_it() -> None:
    pol = get_policy()
    assert len(pol.countries) == 250 and pol.home_country == "RW" and pol.countries["RW"] == "Rwanda"
    assert all(len(c) == 2 and c.isupper() for c in pol.countries)
    assert {"XK", "KE", "NG", "GB", "US", "CI", "SZ"} <= set(pol.countries)
    assert not {"UK", "EU", "UN", "ZZ"} & set(pol.countries)  # not ISO country codes


# ------------------------------------------------------------------ the deposit and the page (no database)
def test_the_crossref_deposit_carries_a_valid_ror_and_still_passes_the_structural_check() -> None:
    from app.pubmeta.common import Author

    a = make(
        authors=[Author("Amina Uwase", "University of Kigali", None, "RW", "03vek6s52"), Author("B C", "X", None, "KE")]
    )
    xml = crossref.build_deposit(a, depositor_name="UoK", depositor_email="JETED@uok.ac.rw", registrant="UoK")
    assert 'institution_id type="ror">https://ror.org/03vek6s52<' in xml and xml.count("institution_id") == 2
    assert xml.index("<institution_name>University of Kigali") < xml.index("<institution_id")
    assert crossref.check_structure(xml) == []
    assert crossref.check_structure(xml.replace("https://ror.org/03vek6s52", "https://ror.org/03vek6s53"))


def test_authors_without_a_ror_produce_no_empty_element() -> None:
    xml = crossref.build_deposit(make(), depositor_name="UoK", depositor_email="JETED@uok.ac.rw", registrant="UoK")
    assert "institution_id" not in xml
    assert not any(k == "citation_author_institution_ror" for k, _ in landing.scholar_tags(make()))


# ------------------------------------------------------------------ the author endpoint
def put_authors(author: Actor, ms: str, **over: object):
    body = {"name": "A B", "affiliation": "UoK", "email": "a@example.org", "corresponding": True, **over}
    return author.put(f"/manuscripts/{ms}/authors", json={"authors": [body]})


def test_country_and_ror_are_validated_normalised_and_stored(author: Actor) -> None:
    ms = author.new_draft()
    r = put_authors(author, ms, country="rw", ror_id="https://ror.org/03VEK6S52")
    assert r.status_code == 200, r.text
    a = author.get(f"/manuscripts/{ms}").json()["authors"][0]
    assert a["country"] == "RW" and a["ror_id"] == "03vek6s52"
    for bad in (
        {"country": "Rwanda"},
        {"country": "ZZ"},
        {"country": "UK"},
        {"country": "R"},
        {"ror_id": "03vek6s53"},
        {"ror_id": "nonsense"},
    ):
        assert put_authors(author, ms, **bad).status_code == 422, bad
    again = author.get(f"/manuscripts/{ms}").json()["authors"][0]
    assert again["country"] == "RW" and again["ror_id"] == "03vek6s52"  # failed saves changed nothing


def test_blank_country_and_ror_are_accepted_in_a_draft_and_stored_as_null(author: Actor) -> None:
    ms = author.new_draft()
    assert put_authors(author, ms, country="", ror_id="").status_code == 200
    a = author.get(f"/manuscripts/{ms}").json()["authors"][0]
    assert a["country"] is None and a["ror_id"] is None


def test_submission_needs_a_country_for_every_author_but_not_a_ror(author: Actor) -> None:
    ms = author.new_draft()
    fill_draft(author, ms)
    put_authors(author, ms, affiliation="University of Kigali")  # no country
    probs = {p["field"]: p["message"] for p in author.post(f"/manuscripts/{ms}/submit").json()["problems"]}
    assert "country" in probs["authors.1"]
    put_authors(author, ms, affiliation="University of Kigali", country="RW")
    r = author.post(f"/manuscripts/{ms}/submit")
    assert r.status_code == 200, r.text  # country given, no ROR: fine


def test_the_database_refuses_malformed_values_whatever_the_route(admin: psycopg.Connection, author: Actor) -> None:
    ms = author.new_draft()
    put_authors(author, ms, country="RW")
    for col, val in (("country", "rw"), ("country", "RWA"), ("ror_id", "03VEK6S52"), ("ror_id", "03vek6s5")):
        with pytest.raises(psycopg.errors.CheckViolation):
            admin.execute(f"UPDATE manuscript_authors SET {col} = %s WHERE manuscript_id = %s", (val, ms))
        admin.rollback()


def test_the_openapi_contract_documents_the_new_author_fields() -> None:
    text = Path("openapi.yaml").read_text(encoding="utf-8")
    assert "country:" in text and "ror_id:" in text


# ------------------------------------------------------------------ the frozen record, the public API and the dashboard
def rewrite_authors(admin: psycopg.Connection, art: str, authors_json: str) -> None:
    """Edit the frozen record the way only a superuser can (triggers off for this statement), to set up a scenario."""
    admin.execute("SET session_replication_role = replica")
    admin.execute(
        "UPDATE articles SET metadata = jsonb_set(metadata, '{authors}', %s::jsonb) WHERE id = %s", (authors_json, art)
    )
    admin.execute("SET session_replication_role = DEFAULT")


@pytest.fixture()
def published(app, admin, author, eic) -> dict[str, str]:
    reset_publication(admin, publication=GOOD_PUB)
    new_issue(eic, 5, 1, 2027)
    ms, editor = to_production(app, admin, author, eic)
    admin.execute("UPDATE manuscript_authors SET country = 'KE', ror_id = '03vek6s52' WHERE manuscript_id = %s", (ms,))
    approve(author, ms, send_proofs(editor, ms))
    art = str(admin.execute("SELECT id FROM articles WHERE manuscript_id = %s", (ms,)).fetchone()[0])
    return {"ms": ms, "art": art}


def test_the_published_snapshot_keeps_country_and_ror(admin: psycopg.Connection, published: dict[str, str]) -> None:
    md = admin.execute("SELECT metadata FROM articles WHERE id = %s", (published["art"],)).fetchone()[0]
    assert md["authors"][0]["country"] == "KE" and md["authors"][0]["ror_id"] == "03vek6s52"
    assert "email" not in md["authors"][0]  # still never part of the public record


def test_a_later_change_to_the_draft_row_does_not_alter_the_published_record(
    app, admin: psycopg.Connection, published: dict[str, str]
) -> None:
    admin.execute("UPDATE manuscript_authors SET country = 'NG' WHERE manuscript_id = %s", (published["ms"],))
    card = anon(app).get(f"/api/v1/public/articles/{published['art']}").json()
    assert card["authors"][0]["country"] == "KE"


def test_the_public_article_shows_country_and_ror_as_a_link(app, published: dict[str, str]) -> None:
    card = anon(app).get(f"/api/v1/public/articles/{published['art']}").json()
    au = card["authors"][0]
    assert au["country"] == "KE" and au["ror"] == "https://ror.org/03vek6s52"


def test_the_deposit_made_at_publication_carries_the_ror(admin: psycopg.Connection, published: dict[str, str]) -> None:
    xml = admin.execute("SELECT deposit_xml FROM doi_deposits WHERE article_id = %s", (published["art"],)).fetchone()[0]
    assert "https://ror.org/03vek6s52" in xml and crossref.check_structure(xml) == []


def test_the_dashboard_measures_international_participation(
    admin: psycopg.Connection, eic: Actor, published: dict[str, str]
) -> None:
    rep = eic.get("/admin/indexing").json()
    f = rep["facts"]
    assert f["author_count"] == 1 and f["author_countries"] == 1 and f["author_country_share"] == 1.0
    assert f["intl_author_share"] == 1.0  # a Kenyan author, home country Rwanda
    assert f["ror_share"] == 1.0
    row = next(m for m in rep["monitor"] if m["key"] == "intl")
    assert row["status"] == "watch" and "100% of authors from outside the home country, 1 countries" in row["value"]
    # three countries meets the project benchmark
    rewrite_authors(
        admin,
        published["art"],
        '[{"name":"A","affiliation":"x","country":"RW"},{"name":"B","affiliation":"y","country":"KE"},'
        '{"name":"C","affiliation":"z","country":"NG"},{"name":"D","affiliation":"w"}]',
    )
    rep = eic.get("/admin/indexing").json()
    row = next(m for m in rep["monitor"] if m["key"] == "intl")
    assert row["status"] == "ok" and rep["facts"]["author_countries"] == 3
    assert rep["facts"]["author_country_share"] == 0.75 and abs(rep["facts"]["intl_author_share"] - 2 / 3) < 1e-9
    crit = next(
        c for c in next(i for i in rep["indexes"] if i["id"] == "scopus")["criteria"] if c["id"] == "intl_authors"
    )
    assert crit["status"] == "met"


def test_articles_with_no_recorded_country_read_as_unknown_not_as_domestic(
    admin: psycopg.Connection, eic: Actor, published: dict[str, str]
) -> None:
    rewrite_authors(admin, published["art"], '[{"name":"A","affiliation":"x"}]')
    rep = eic.get("/admin/indexing").json()
    row = next(m for m in rep["monitor"] if m["key"] == "intl")
    assert row["status"] == "unknown" and rep["facts"]["intl_author_share"] is None


# ------------------------------------------------------------------ the dates on the article (from the same frozen record)
def test_the_article_shows_when_it_was_received_accepted_and_published(app, admin, published: dict[str, str]) -> None:
    card = anon(app).get(f"/api/v1/public/articles/{published['art']}").json()
    assert card["received_at"] and card["accepted_at"] and card["revised_at"] is None  # no revision round in this paper
    assert card["received_at"] <= card["accepted_at"] <= card["published_at"]
    page = anon(app).get(f"/api/v1/public/articles/{published['art']}/html").text
    for label in ("Received", "Accepted", "Published"):
        assert f"<dt>{label}</dt>" in page
    assert "<dt>Revised</dt>" not in page
    assert page.index("<dt>Received</dt>") < page.index("<dt>Accepted</dt>") < page.index("<dt>Published</dt>")


def test_a_paper_that_went_through_revision_shows_the_revised_date(app, admin, author, eic) -> None:
    reset_publication(admin, publication=GOOD_PUB)
    new_issue(eic, 6, 1, 2027)
    ms, editor = to_production(app, admin, author, eic)
    admin.execute(
        "INSERT INTO timeline_events (manuscript_id, at, to_state, actor_role) VALUES (%s, now(), 'REVISION_SUBMITTED', 'author')",
        (ms,),
    )
    approve(author, ms, send_proofs(editor, ms))
    art = str(admin.execute("SELECT id FROM articles WHERE manuscript_id = %s", (ms,)).fetchone()[0])
    card = anon(app).get(f"/api/v1/public/articles/{art}").json()
    assert card["revised_at"] and card["received_at"] <= card["revised_at"] <= card["published_at"]
    assert "<dt>Revised</dt>" in anon(app).get(f"/api/v1/public/articles/{art}/html").text

"""Indexing readiness dashboard: honest facts, per-index checklists, nothing unknown reported as met. Needs PostgreSQL 16."""

from __future__ import annotations

import psycopg
import pytest

from app import indexing as ix
from tests.prodhelpers import GOOD_PUB, new_issue, published_article, reset_publication
from tests.reviewhelpers import app, author, eic, scanner, storage  # noqa: F401
from tests.subhelpers import Actor

INDEXES = [
    "issn",
    "crossref",
    "scholar",
    "openalex",
    "base",
    "core",
    "semanticscholar",
    "dimensions",
    "road",
    "repec",
    "doaj",
    "ajol",
    "ebsco",
    "proquest",
    "scopus",
    "wos",
]
MEASURES = ["regularity", "doi", "metadata", "board", "intl", "review", "citations", "ethics", "links"]


@pytest.fixture(autouse=True)
def _clean(admin: psycopg.Connection) -> None:
    reset_publication(admin)


def crit(rep: dict, index: str, cid: str) -> dict:  # type: ignore[type-arg]
    return next(c for c in next(i for i in rep["indexes"] if i["id"] == index)["criteria"] if c["id"] == cid)


def test_the_eight_services_and_the_monitored_measures_are_all_present(app, admin, eic) -> None:
    r = eic.get("/admin/indexing")
    assert r.status_code == 200, r.text
    rep = r.json()
    assert [i["id"] for i in rep["indexes"]] == INDEXES
    assert [m["key"] for m in rep["monitor"]] == MEASURES + [] or set(MEASURES) <= {m["key"] for m in rep["monitor"]}
    stages = {i["id"]: i["stage"] for i in rep["indexes"]}
    assert stages["issn"] == "Registration required" and stages["scholar"] == "Discovery configuration"
    assert Actor(app, admin, "admin").get("/admin/indexing").status_code == 200


def test_an_empty_journal_has_gaps_and_unknowns_but_never_a_pass_by_default(app, admin, eic) -> None:
    rep = eic.get("/admin/indexing").json()
    by = {i["id"]: i for i in rep["indexes"]}
    assert by["issn"]["verdict"] == "gaps" and by["crossref"]["verdict"] == "gaps"
    assert crit(rep, "scopus", "citations")["status"] == "not_connected"
    assert crit(rep, "scopus", "history")["status"] == "unknown"  # no articles: cannot say
    assert crit(rep, "scopus", "peer_review_public")["status"] == "unknown"  # a person must confirm
    assert all(i["verdict"] != "ready" for i in rep["indexes"])
    states = {m["key"]: m["status"] for m in rep["monitor"]}
    assert (
        states["citations"] == "not_connected" and states["metadata"] == "unknown" and states["regularity"] == "unknown"
    )
    assert "eligible" not in str(rep).lower().replace("eligibility", "")


def test_only_the_editor_in_chief_and_admins_may_read_or_change_it(app, admin, author) -> None:
    for role in ("author", "reviewer", "editor", "production"):
        a = Actor(app, admin, role)
        assert a.get("/admin/indexing").status_code == 403, role
        assert a.put("/admin/indexing", json={"issues_per_year": 4}).status_code == 403, role


def test_a_published_article_is_measured_from_the_real_record(app, admin, author, eic) -> None:
    reset_publication(admin, publication={**GOOD_PUB})
    new_issue(eic)
    published_article(app, admin, author, eic)
    rep = eic.get("/admin/indexing").json()
    f = rep["facts"]
    assert f["published_count"] == 1 and f["open_license_share"] == 1.0
    assert f["landing_ok_share"] == 1.0 and f["oai_ok"] is True
    assert f["issn_online"] is True and f["doi_prefix_set"] is True
    assert crit(rep, "scholar", "landing_ok")["status"] == "met" and crit(rep, "openalex", "oai_ok")["status"] == "met"
    assert crit(rep, "issn", "issn_online")["status"] == "met"
    # a deposit file exists, but nobody has recorded Crossref accepting it: that must not read as success
    assert f["doi_deposits_prepared"] == 1 and f["doi_deposit_success"] == 0
    assert crit(rep, "crossref", "doi_deposit")["status"] == "not_met"
    admin.execute("UPDATE doi_deposits SET status = 'succeeded'")
    assert crit(eic.get("/admin/indexing").json(), "crossref", "doi_deposit")["status"] == "met"
    assert crit(rep, "scopus", "history")["status"] == "not_met"  # published today, not two years ago


def test_details_the_system_cannot_see_are_recorded_validated_and_audited(app, admin, eic) -> None:
    board = [
        {"name": "A One", "affiliation": "University of Kigali", "country": "Rwanda"},
        {"name": "B Two", "affiliation": "University of Lagos", "country": "Nigeria"},
        {"name": "C Three", "affiliation": "University of Nairobi", "country": "Kenya"},
    ]
    r = eic.put(
        "/admin/indexing",
        json={
            "issues_per_year": 4,
            "board": board,
            "facts": {"peer_review_public": True, "ethics_public": True},
            "tracker": {"scopus": {"deadline": "2020-01-01", "docs": {"0": True}}},
        },
    )
    assert r.status_code == 200, r.text
    rep = r.json()
    assert rep["facts"]["board_countries"] == 3 and rep["facts"]["board_institutions"] == 3
    assert (
        crit(rep, "scopus", "intl_board")["status"] == "met"
        and crit(rep, "scopus", "peer_review_public")["status"] == "met"
    )
    assert crit(rep, "scopus", "english")["status"] == "unknown"  # still nobody confirmed this one
    scopus = next(i for i in rep["indexes"] if i["id"] == "scopus")
    assert scopus["deadline"] == "2020-01-01" and scopus["overdue"] is True and scopus["outstanding"] == 2
    assert (
        next(m for m in rep["monitor"] if m["key"] == "regularity")["status"] == "gap"
    )  # target 4 a year, none published
    assert admin.execute("SELECT count(*) FROM audit_events WHERE action = 'settings.indexing'").fetchone()[0] == 1
    # refusals
    assert eic.put("/admin/indexing", json={"facts": {"made_up": True}}).status_code == 422
    assert eic.put("/admin/indexing", json={"tracker": {"nowhere": {"docs": {}}}}).status_code == 422
    assert eic.put("/admin/indexing", json={"tracker": {"scopus": {"docs": {"9": True}}}}).status_code == 422
    assert eic.put("/admin/indexing", json={"issues_per_year": 50}).status_code == 422
    assert eic.put("/admin/indexing", json={"surprise": 1}).status_code == 422
    # a later change keeps what was recorded
    rep2 = eic.put("/admin/indexing", json={"facts": {"english_abstracts": True}}).json()
    assert (
        crit(rep2, "scopus", "peer_review_public")["status"] == "met"
        and crit(rep2, "scopus", "english")["status"] == "met"
    )


# ------------------------------------------------------------------ the evaluator (mirrors J.evalCriterion / J.indexVerdict)
@pytest.mark.parametrize(
    ("crit_", "facts", "status"),
    [
        ({"fact": "x", "op": "true"}, {"x": True}, "met"),
        ({"fact": "x", "op": "true"}, {"x": False}, "not_met"),
        ({"fact": "x", "op": "true"}, {}, "unknown"),
        ({"fact": "x", "op": "true", "manual": True}, {"x": None}, "unknown"),
        ({"fact": "x_share", "op": "gte", "value": 1}, {"x_share": 0.99}, "not_met"),
        ({"fact": "x_share", "op": "gte", "value": 1}, {"x_share": 1.0}, "met"),
        ({"fact": "n", "op": "gte", "value": 24}, {"n": 24}, "met"),
        ({"fact": "n", "op": "gte", "value": 24}, {"n": 0}, "not_met"),
        ({"fact": "c", "op": "true", "external": True}, {"c": True}, "not_connected"),
    ],
)
def test_criterion_evaluation(crit_: dict, facts: dict, status: str) -> None:  # type: ignore[type-arg]
    assert ix.evaluate(crit_, facts)["status"] == status


def test_verdicts() -> None:
    assert ix.verdict(["met", "met"]) == "ready"
    assert ix.verdict(["met", "unknown"]) == "confirm" and ix.verdict(["met", "not_connected"]) == "confirm"
    assert ix.verdict(["met", "not_met", "unknown"]) == "gaps"


def test_a_broken_oai_feed_or_page_is_reported_not_hidden(app, admin, author, eic, monkeypatch) -> None:
    reset_publication(admin, publication={**GOOD_PUB})
    new_issue(eic)
    published_article(app, admin, author, eic)
    assert eic.get("/admin/indexing").json()["facts"]["oai_ok"] is True
    bad = '<OAI-PMH xmlns="http://www.openarchives.org/OAI/2.0/"><error code="badArgument">x</error></OAI-PMH>'
    monkeypatch.setattr(ix.Provider, "respond", lambda self, params: bad)
    rep = eic.get("/admin/indexing").json()
    assert rep["facts"]["oai_ok"] is False and crit(rep, "openalex", "oai_ok")["status"] == "not_met"
    assert next(m for m in rep["monitor"] if m["key"] == "links")["status"] == "gap"
    monkeypatch.setattr(ix.Provider, "respond", lambda self, params: "<not xml")
    assert eic.get("/admin/indexing").json()["facts"]["oai_ok"] is False
    monkeypatch.undo()
    monkeypatch.setattr(ix.landing, "scholar_tags", lambda a: [("citation_title", "x")])
    assert eic.get("/admin/indexing").json()["facts"]["landing_ok_share"] == 0.0


def test_each_service_has_a_status_an_action_and_an_owner_that_a_person_sets(app, admin, eic) -> None:
    rep = eic.get("/admin/indexing").json()
    assert all(i["status"] == "not_configured" and i["action"] == "" and i["owner"] == "" for i in rep["indexes"])
    r = eic.put(
        "/admin/indexing",
        json={
            "tracker": {
                "doaj": {
                    "status": "awaiting_eligibility",
                    "action": "  Reach ten research articles ",
                    "owner": "Managing Editor",
                }
            }
        },
    )
    assert r.status_code == 200, r.text
    d = next(i for i in r.json()["indexes"] if i["id"] == "doaj")
    assert (d["status"], d["action"], d["owner"]) == (
        "awaiting_eligibility",
        "Reach ten research articles",
        "Managing Editor",
    )
    # a later change to one field leaves the others alone; an empty action clears it
    r = eic.put("/admin/indexing", json={"tracker": {"doaj": {"action": ""}}})
    d = next(i for i in r.json()["indexes"] if i["id"] == "doaj")
    assert (d["status"], d["action"], d["owner"]) == ("awaiting_eligibility", "", "Managing Editor")
    for bad in ({"status": "accepted"}, {"status": "eligible"}, {"action": "x" * 301}, {"owner": "x" * 101}):
        assert eic.put("/admin/indexing", json={"tracker": {"doaj": bad}}).status_code == 422, bad
    assert eic.put("/admin/indexing", json={"tracker": {"nowhere": {"status": "confirmed"}}}).status_code == 422


def test_the_status_words_come_from_the_policy_so_they_match_the_prototype(app) -> None:
    from app.policy import get_policy

    assert list(get_policy().raw["indexing_status"]) == [  # type: ignore[call-overload]
        "not_configured",
        "configured",
        "awaiting_eligibility",
        "application_submitted",
        "under_review",
        "confirmed",
        "action_required",
    ]


def test_services_that_need_a_person_to_confirm_stay_unknown_until_they_do(app, admin, eic) -> None:
    rep = eic.get("/admin/indexing").json()
    assert crit(rep, "repec", "repec_archive")["status"] == "unknown"
    eic.put("/admin/indexing", json={"facts": {"repec_archive": True}})
    assert crit(eic.get("/admin/indexing").json(), "repec", "repec_archive")["status"] == "met"
    assert crit(rep, "ebsco", "history")["status"] == "unknown"  # no articles: cannot say

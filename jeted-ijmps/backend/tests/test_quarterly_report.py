"""Quarterly report: every measure against a known quarter (2021 Q2), the management copy's small-figure rule, access, and the download.

The scenario is built once per module through the real workflow (six published articles), then dated into 2021 so that nothing
the other tests create (they all use today's date) can touch the figures. Needs PostgreSQL 16.
"""

from __future__ import annotations

import json
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

import psycopg
import pytest
from psycopg.types.json import Jsonb

from app import quarterly
from app.policy import get_policy
from tests.conftest import make_user
from tests.prodhelpers import GOOD_PUB, new_issue, published_article, reset_publication
from tests.reviewhelpers import anon, app, author, eic, scanner, storage  # noqa: F401
from tests.subhelpers import Actor

URL = "/admin/reports/quarterly"
Q2 = {"year": 2021, "quarter": 2}
SCRIPT = "<script>alert(1)</script>"
_built: dict[str, Any] = {}


@contextmanager
def triggers_off(admin: psycopg.Connection):
    """Edit the frozen records the way only a superuser can, to arrange a scenario (CHECK constraints still apply)."""
    admin.execute("SET session_replication_role = replica")
    try:
        yield
    finally:
        admin.execute("SET session_replication_role = DEFAULT")


def at(y: int, m: int, d: int) -> datetime:
    return datetime(y, m, d, 12, 0, tzinfo=UTC)


def build(app, admin, author, eic) -> dict[str, Any]:
    key = str(admin.info.dbname)
    if key in _built:
        return _built[key]
    reset_publication(admin, publication={**GOOD_PUB})
    new_issue(eic, 9, 1, 2027)
    made = [published_article(app, admin, author, eic) for _ in range(6)]  # (manuscript id, article id)
    types = ["research-article", "case-study", "data-paper", "book-review", "editorial", "research-article"]
    people = [  # country, orcid, ror_id, affiliation
        ("RW", "0000-0002-1825-0097", "03vek6s52", "University of Kigali, School of Business"),
        ("KE", "0000-0002-1825-0097", None, "Other University 2"),
        ("NG", None, None, "Other University 3"),
        ("GH", "0000-0002-1825-0097", None, ""),
        ("RW", None, None, "Other University 5"),
        ("UG", None, None, "Other University 6"),
    ]
    with triggers_off(admin):
        for i, ((ms, art), kind, (country, orcid, ror, aff)) in enumerate(
            zip(made, types, people, strict=True), start=1
        ):
            q1 = i == 6  # the sixth article belongs to the first quarter, so it counts for the year to date only
            rec = at(2021, 1, 20) if q1 else at(2021, 4, 2)
            decided = at(2021, 2, 1) if q1 else rec + timedelta(days=10 * i)  # 12 Apr, 22 Apr, 2 May, 12 May, 22 May
            published = decided + timedelta(days=20)
            admin.execute("UPDATE manuscripts SET received_at = %s WHERE id = %s", (rec, ms))
            admin.execute("UPDATE manuscript_authors SET affiliation = %s WHERE manuscript_id = %s", (aff, ms))
            admin.execute("UPDATE editorial_decisions SET decided_at = %s WHERE manuscript_id = %s", (decided, ms))
            admin.execute(
                "UPDATE timeline_events SET at = %s WHERE manuscript_id = %s AND to_state = 'EDITOR_ASSIGNED'",
                (rec + timedelta(days=3), ms),
            )
            admin.execute(
                "UPDATE articles SET published_at = %s, updated_at = %s, metadata = metadata || %s WHERE id = %s",
                (
                    published,
                    published,
                    Jsonb(
                        {
                            "article_type": kind,
                            "authors": [
                                {
                                    "name": "Dr A. Person",
                                    "affiliation": aff,
                                    "orcid": orcid,
                                    "country": country,
                                    "ror_id": ror,
                                }
                            ],
                        }
                    ),
                    art,
                ),
            )
        # decisions 3 and 4 were made by the rule
        admin.execute(
            "UPDATE editorial_decisions SET automatic = true, decided_by = NULL WHERE manuscript_id IN (%s, %s)",
            (made[0][0], made[1][0]),
        )
        # a desk rejection in the quarter: received 2 April, screened and rejected 7 April
        j = admin.execute("SELECT id FROM journals WHERE code = 'JETED'").fetchone()[0]
        who = make_user(admin, "desk")
        desk = admin.execute(
            "INSERT INTO manuscripts (journal_id, submitter_id, state, tracking_no, title, received_at) "
            "VALUES (%s, %s, 'REJECTED', 'Q2-DESK', 'A desk-rejected paper', %s) RETURNING id",
            (j, who, at(2021, 4, 2)),
        ).fetchone()[0]
        admin.execute(
            "INSERT INTO manuscript_authors (manuscript_id, position, name, affiliation) VALUES (%s, 1, 'Dr Desk Author', 'Other University 7')",
            (desk,),
        )
        admin.execute(
            "INSERT INTO editorial_decisions (manuscript_id, round, type, letter, decided_by, decided_at) "
            "VALUES (%s, 1, 'desk_reject', 'Outside the scope of the journal, with reasons given.', %s, %s)",
            (desk, who, at(2021, 4, 7)),
        )
        # three manuscripts received in the first quarter, so the quarter after has something to be compared with
        for n in range(3):
            admin.execute(
                "INSERT INTO manuscripts (journal_id, submitter_id, state, tracking_no, title, received_at) "
                "VALUES (%s, %s, 'SUBMITTED', %s, 'An earlier paper', %s)",
                (j, who, f"Q1-{n}", at(2021, 2, 1)),
            )
        # four review invitations on the first article: two reports (one on time, one late), one accepted, one declined
        rv = [make_user(admin, "rv") for _ in range(4)]
        for u, status, resp, sub, due, reason in [
            (rv[0], "submitted", at(2021, 4, 10), at(2021, 4, 20), at(2021, 4, 24), None),
            (rv[1], "submitted", at(2021, 4, 10), at(2021, 5, 20), at(2021, 5, 1), None),
            (rv[2], "accepted", at(2021, 4, 12), None, at(2021, 5, 3), None),
            (rv[3], "declined", at(2021, 4, 12), None, None, "No time"),
        ]:
            admin.execute(
                "INSERT INTO review_assignments (manuscript_id, round, reviewer_id, status, invited_at, accepted_at, "
                "responded_at, due_at, submitted_at, decline_reason) VALUES (%s, 1, %s, %s::review_status, %s, %s, %s, %s, %s, %s)",
                (made[0][0], u, status, at(2021, 4, 3), None if status == "declined" else resp, resp, due, sub, reason),
            )
        # deposits: Crossref accepted three of the five Q2 articles
        admin.execute(
            "UPDATE doi_deposits SET status = 'succeeded' WHERE article_id IN (%s, %s, %s)",
            (made[0][1], made[1][1], made[2][1]),
        )
        admin.execute(
            "UPDATE articles SET retracted_at = %s, retraction_notice = 'Retracted by the editors after an integrity review.' WHERE id = %s",
            (at(2021, 6, 20), made[4][1]),
        )
        admin.execute("UPDATE issues SET status = 'published', published_at = %s WHERE volume = 9", (at(2021, 6, 30),))
    admin.execute(
        "UPDATE journals SET settings = jsonb_set(settings, '{indexing}', %s::jsonb) WHERE code = 'JETED'",
        (
            json.dumps(
                {
                    "board": [
                        {"name": "Prof. One", "affiliation": "A", "country": "Rwanda"},
                        {"name": "Prof. Two", "affiliation": "B", "country": "Kenya"},
                        {"name": "Prof. Three", "affiliation": "C", "country": "kenya"},
                        {"name": "Prof. Four", "affiliation": "D"},
                    ],
                    "tracker": {
                        "doaj": {
                            "status": "under_review",
                            "action": SCRIPT + " reply to Ada Okoro",
                            "owner": "Ada Okoro",
                        }
                    },
                }
            ),
        ),
    )
    _built[key] = {"made": made}
    return _built[key]


@pytest.fixture()
def scenario(app, admin, author, eic) -> dict[str, Any]:
    return build(app, admin, author, eic)


def kpis(rep: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {k["key"]: k for s in rep["sections"] for k in s["kpis"]}


def get(eic: Actor, audience: str = "editor", **period: int) -> dict[str, Any]:
    r = eic.get(URL, params={**(period or Q2), "audience": audience})
    assert r.status_code == 200, r.text
    return r.json()  # type: ignore[no-any-return]


# ------------------------------------------------------------------ pure pieces
def test_a_quarter_runs_from_its_first_instant_to_the_first_instant_of_the_next() -> None:
    assert quarterly.bounds(2021, 2) == (datetime(2021, 4, 1, tzinfo=UTC), datetime(2021, 7, 1, tzinfo=UTC))
    assert quarterly.bounds(2021, 4)[1] == datetime(2022, 1, 1, tzinfo=UTC)
    assert [quarterly.quarter_of(datetime(2021, m, 1, tzinfo=UTC))[1] for m in range(1, 13)] == [
        1,
        1,
        1,
        2,
        2,
        2,
        3,
        3,
        3,
        4,
        4,
        4,
    ]
    assert quarterly.quarter_of(datetime(2021, 6, 30, 23, 59, tzinfo=UTC)) == (2021, 2)
    assert quarterly.quarter_of(datetime(2021, 7, 1, tzinfo=UTC)) == (2021, 3)


def test_figures_are_rounded_the_way_people_expect() -> None:
    assert quarterly._display("percent", 0.835) == "84%"
    assert quarterly._display("percent", 0.5) == "50%"
    assert quarterly._display("percent_change", 0.5) == "+50%"
    assert quarterly._display("percent_change", -0.25) == "-25%"
    assert quarterly._display("percent_change", 0.0) == "0%"
    assert quarterly._display("days", 25) == "25.0 days"
    assert quarterly._display("count", 6) == "6"


def test_the_policy_and_the_code_know_the_same_measures() -> None:
    spec = get_policy().raw["quarterly"]
    keys = [k["key"] for s in spec["sections"] for k in s["kpis"]]  # type: ignore[index]
    assert len(keys) == len(set(keys)) == 24
    assert {k["unit"] for s in spec["sections"] for k in s["kpis"]} == {"count", "percent", "percent_change", "days"}  # type: ignore[index]
    assert all(k["def"].strip() for s in spec["sections"] for k in s["kpis"])  # type: ignore[index]
    assert len(spec["notMeasured"]) == 7  # type: ignore[index]


# ------------------------------------------------------------------ the figures
def test_the_editor_in_chief_sees_every_measure_of_the_quarter(scenario, eic) -> None:
    rep = get(eic)
    k = kpis(rep)
    assert rep["period"]["label"] == "2021 Q2" and rep["audience"] == "editor"
    assert set(k) == {x["key"] for s in get_policy().raw["quarterly"]["sections"] for x in s["kpis"]}  # type: ignore[index]
    shown = {key: v["display"] for key, v in k.items()}
    assert shown["submissions_received"] == "6"  # five published, one desk-rejected
    assert shown["submissions_change"] == "+50%"  # four received in the first quarter
    assert shown["outside_institution_share"] == "83%"  # one of six has an author from the University of Kigali
    assert shown["decisions_made"] == "6" and shown["automatic_decision_share"] == "33%"
    assert shown["acceptance_rate"] == "83%"  # 5 accepted, 1 desk-rejected
    assert shown["days_to_screening"] == "3.0 days"  # five editor assignments after 3 days, the desk rejection after 5
    assert shown["days_to_first_decision"] == "25.0 days"  # 5, 10, 20, 30, 40 and 50 days: median of 20 and 30
    assert shown["days_acceptance_to_publication"] == "20.0 days"
    assert (
        shown["reviewer_acceptance_rate"] == "75%"
        and shown["reviews_submitted"] == "2"
        and shown["reviews_on_time_share"] == "50%"
    )
    assert shown["articles_published"] == "5" and shown["research_articles_published"] == "3"
    assert shown["research_articles_year_to_date"] == "4"  # plus the sixth, published in February
    assert shown["issues_published"] == "1"
    assert shown["author_countries"] == "4" and shown["international_author_share"] == "60%"
    assert shown["orcid_share"] == "60%" and shown["ror_share"] == "20%" and shown["board_countries"] == "2"
    assert shown["doi_deposit_success_share"] == "60%" and shown["metadata_complete_share"] == "80%"
    assert shown["retractions"] == "1"
    assert all(v["status"] == "measured" for v in k.values())


def test_a_quarter_with_nothing_in_it_says_so_and_never_shows_a_zero_rate(scenario, eic) -> None:
    k = kpis(get(eic, year=2020, quarter=1))
    assert k["submissions_received"]["display"] == "0" and k["submissions_received"]["status"] == "measured"
    for key in (
        "acceptance_rate",
        "days_to_first_decision",
        "orcid_share",
        "metadata_complete_share",
        "reviews_on_time_share",
        "outside_institution_share",
    ):
        assert k[key]["status"] == "no_data" and k[key]["value"] is None, key
    assert k["submissions_change"]["status"] == "no_data"


def test_without_a_doi_prefix_the_deposit_measure_is_not_connected(scenario, admin, eic) -> None:
    before = admin.execute("SELECT settings FROM journals WHERE code = 'JETED'").fetchone()[0]
    admin.execute("UPDATE journals SET settings = settings #- '{publication,doi_prefix}' WHERE code = 'JETED'")
    try:
        row = kpis(get(eic))["doi_deposit_success_share"]
        assert row["status"] == "not_connected" and "DOI prefix" in row["note"] and row["value"] is None
    finally:
        admin.execute("UPDATE journals SET settings = %s WHERE code = 'JETED'", (Jsonb(before),))


def test_the_report_carries_the_indexing_status_and_what_it_does_not_measure(scenario, eic) -> None:
    rep = get(eic)
    assert len(rep["indexing"]) == 16
    doaj = next(x for x in rep["indexing"] if x["id"] == "doaj")
    assert doaj["status"] == "under_review" and doaj["action"].endswith("Ada Okoro") and doaj["owner"] == "Ada Okoro"
    assert [n["label"] for n in rep["not_measured"]][:2] == [
        "Website uptime and security incidents",
        "Downloads and readership",
    ]


def test_a_record_on_the_first_instant_of_a_quarter_belongs_to_it_and_not_to_the_one_before(
    scenario, admin, eic
) -> None:
    """2019 has nothing else in it. Q2 is [1 Apr, 1 Jul) and Q3 is [1 Jul, 1 Oct)."""
    first_q2, last_q2, first_q3 = (
        datetime(2019, 4, 1, tzinfo=UTC),
        datetime(2019, 6, 30, 23, 59, 59, tzinfo=UTC),
        datetime(2019, 7, 1, tzinfo=UTC),
    )
    j = admin.execute("SELECT id FROM journals WHERE code = 'JETED'").fetchone()[0]
    who = make_user(admin, "edge")
    with triggers_off(admin):
        ms = []
        for n, when in enumerate((first_q2, last_q2, first_q3)):
            ms.append(
                admin.execute(
                    "INSERT INTO manuscripts (journal_id, submitter_id, state, tracking_no, title, received_at) "
                    "VALUES (%s, %s, 'SUBMITTED', %s, 'Edge', %s) RETURNING id",
                    (j, who, f"EDGE-{n}", when),
                ).fetchone()[0]
            )
        for m, when in ((ms[0], first_q2), (ms[2], first_q3)):
            admin.execute(
                "INSERT INTO editorial_decisions (manuscript_id, round, type, letter, decided_by, decided_at) "
                "VALUES (%s, 1, 'desk_reject', 'Outside the scope of the journal, with reasons given.', %s, %s)",
                (m, who, when),
            )
            admin.execute(
                "INSERT INTO review_assignments (manuscript_id, round, reviewer_id, status, invited_at, accepted_at, responded_at, due_at, submitted_at) "
                "VALUES (%s, 1, %s, 'submitted', %s, %s, %s, %s, %s)",
                (m, make_user(admin, "edge-rv"), when, when, when, when, when),
            )
    q2, q3 = kpis(get(eic, year=2019, quarter=2)), kpis(get(eic, year=2019, quarter=3))
    for key, want in (("submissions_received", "2"), ("decisions_made", "1"), ("reviews_submitted", "1")):
        assert q2[key]["display"] == want, ("Q2", key)
    for key, want in (("submissions_received", "1"), ("decisions_made", "1"), ("reviews_submitted", "1")):
        assert q3[key]["display"] == want, ("Q3", key)
    assert q3["submissions_change"]["display"] == "-50%"  # one against two the quarter before


# ------------------------------------------------------------------ the management copy
def test_management_sees_only_figures_resting_on_five_or_more_cases(scenario, eic) -> None:
    k = kpis(get(eic, "management"))
    shown = {key: v["display"] for key, v in k.items() if v["status"] == "measured"}
    assert shown == {
        "submissions_received": "6",
        "decisions_made": "6",
        "days_to_screening": "3.0 days",
        "days_to_first_decision": "25.0 days",
        "days_acceptance_to_publication": "20.0 days",
        "articles_published": "5",
        "author_countries": "4",
        "board_countries": "2",
    }
    withheld = {key for key, v in k.items() if v["status"] == "withheld"}
    assert withheld == set(k) - set(shown)
    for key in withheld:
        assert k[key]["value"] is None and not any(
            ch.isdigit() for ch in k[key]["display"].replace("fewer than 5", "")
        ), key


def test_a_median_is_withheld_when_fewer_than_five_cases_stand_behind_it(scenario, eic) -> None:
    k = kpis(get(eic, "management", year=2021, quarter=1))  # one manuscript was screened in the first quarter
    assert k["days_to_screening"]["status"] == "withheld" and k["days_to_screening"]["value"] is None
    assert (
        kpis(get(eic, year=2021, quarter=1))["days_to_screening"]["display"] == "3.0 days"
    )  # the editor in chief still sees it


def test_a_count_of_zero_is_withheld_for_management_but_shown_to_the_editor_in_chief(scenario, eic) -> None:
    assert kpis(get(eic, year=2020, quarter=1))["submissions_received"]["display"] == "0"
    k = kpis(get(eic, "management", year=2020, quarter=1))
    assert k["submissions_received"]["status"] == "withheld" and k["submissions_received"]["value"] is None


def test_the_management_copy_leaves_out_the_tracker_free_text(scenario, eic) -> None:
    doaj = next(x for x in get(eic, "management")["indexing"] if x["id"] == "doaj")
    assert doaj["status"] == "under_review" and doaj["action"] is None and doaj["owner"] is None
    assert "Ada Okoro" not in json.dumps(get(eic, "management"), default=str)


def test_neither_copy_holds_a_title_or_a_name(scenario, admin, eic) -> None:
    names = [r[0] for r in admin.execute("SELECT title FROM manuscripts WHERE title <> ''")]
    names += [r[0] for r in admin.execute("SELECT name FROM manuscript_authors")]
    names += [r[0] for r in admin.execute("SELECT name FROM users")]
    for audience in ("editor", "management"):
        blob = json.dumps(get(eic, audience), default=str)
        leaked = [n for n in set(names) if len(n) > 6 and n in blob and n != "Ada Okoro"]
        assert not leaked, (audience, leaked)
    assert "Dr A. Person" not in json.dumps(get(eic), default=str)


# ------------------------------------------------------------------ access and input
def test_only_the_editor_in_chief_and_admins_may_read_it(app, admin, scenario) -> None:
    for role in ("author", "reviewer", "editor", "production", "office", "integrity"):
        a = Actor(app, admin, role)
        assert a.get(URL).status_code == 403, role
        assert a.get(URL + "/html").status_code == 403, role
    assert Actor(app, admin, "admin").get(URL, params=Q2).status_code == 200
    assert anon(app).get("/api/v1" + URL).status_code == 401


def test_the_period_is_checked(eic) -> None:
    now = datetime.now(UTC)
    cy, cq = quarterly.quarter_of(now)
    rep = eic.get(URL).json()
    assert rep["period"]["label"] == f"{cy} Q{cq}"  # neither given: the current quarter
    assert eic.get(URL, params={"year": cy + 1, "quarter": 1}).status_code == 422
    assert eic.get(URL, params={"year": cy, "quarter": cq}).status_code == 200
    assert eic.get(URL, params={"year": 2021}).status_code == 422
    assert eic.get(URL, params={"quarter": 2}).status_code == 422
    assert eic.get(URL, params={"year": 2021, "quarter": 5}).status_code == 422
    assert eic.get(URL, params={"year": 2021, "quarter": 0}).status_code == 422
    assert eic.get(URL, params={"year": 1999, "quarter": 1}).status_code == 422
    assert eic.get(URL, params={**Q2, "audience": "public"}).status_code == 422


# ------------------------------------------------------------------ the download
def test_the_download_is_a_standalone_escaped_page(scenario, eic) -> None:
    r = eic.get(URL + "/html", params={**Q2, "audience": "editor"})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/html")
    assert r.headers["content-disposition"] == 'attachment; filename="quarterly-report-2021-Q2-editor.html"'
    assert r.headers["content-security-policy"] == "default-src 'none'; style-src 'unsafe-inline'"
    assert r.headers["cache-control"] == "no-store"
    page = r.text
    assert (
        "<script" not in page and "&lt;script&gt;alert(1)&lt;/script&gt;" in page
    )  # the tracker note is shown, never run
    assert (
        "quarterly report, 2021 Q2" in page
        and "Submissions received" in page
        and "What this report does not measure" in page
    )
    assert "http://" not in page and "https://" not in page  # no outside request of any kind
    assert "Period: 01 Apr 2021 to 30 Jun 2021" in page


def test_the_management_download_has_no_small_figures_and_no_free_text(scenario, eic) -> None:
    page = eic.get(URL + "/html", params={**Q2, "audience": "management"}).text
    assert "Ada Okoro" not in page and "not shown in this copy" in page and "withheld" in page.lower()
    assert (
        "attachment" in eic.get(URL + "/html", params={**Q2, "audience": "management"}).headers["content-disposition"]
    )

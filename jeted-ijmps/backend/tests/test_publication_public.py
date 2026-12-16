"""B6 public side over HTTP: article pages, Google Scholar tags, citations, galleys, OAI-PMH — and what must NEVER appear."""

from __future__ import annotations

import re

import psycopg
import pytest
from lxml import etree, html

from tests.prodhelpers import (
    GOOD_PUB,
    JATS,
    approve,
    galley,
    new_issue,
    reset_publication,
    send_proofs,
    to_production,
)
from tests.reviewhelpers import anon, app, author, eic, scanner, storage  # noqa: F401

OAI = {
    "o": "http://www.openarchives.org/OAI/2.0/",
    "dc": "http://purl.org/dc/elements/1.1/",
    "d": "http://www.openarchives.org/OAI/2.0/oai_dc/",
}
EVIL_TITLE = 'Trade "shocks" <script>alert(1)</script> & growth\nER  - \nTY  - JOUR'


@pytest.fixture(autouse=True)
def _clean(admin: psycopg.Connection) -> None:
    reset_publication(admin, publication=GOOD_PUB)


@pytest.fixture()
def pub(app, admin, author, eic) -> dict[str, str]:
    """One published article with an awkward title, an XML galley, and a private review trail that must stay private."""
    new_issue(eic, 4, 2, 2027)
    ms, editor = to_production(app, admin, author, eic, title=EVIL_TITLE)
    admin.execute(
        "UPDATE manuscripts SET abstract = %s, funding = 'Secret Grant 42' WHERE id = %s",
        ("First paragraph of the abstract.\n\nSecond <b>paragraph</b>.", ms),
    )
    admin.execute("UPDATE manuscript_authors SET orcid = '0000-0002-1825-0097' WHERE manuscript_id = %s", (ms,))
    assert galley(editor, ms, JATS, kind="galley_xml", name="a.xml").status_code == 201
    approve(author, ms, send_proofs(editor, ms))
    art = admin.execute("SELECT id FROM articles WHERE manuscript_id = %s", (ms,)).fetchone()[0]
    tracking = admin.execute("SELECT tracking_no FROM manuscripts WHERE id = %s", (ms,)).fetchone()[0]
    return {"ms": ms, "art": str(art), "tracking": tracking, "author_email": author.email, "editor_email": editor.email}


def get(app: object, path: str, **kw: object):
    return anon(app).get("/api/v1" + path, **kw)


# ------------------------------------------------------------------ the article page and Google Scholar tags
def test_landing_page_carries_the_scholar_tags(app, pub) -> None:
    r = get(app, f"/public/articles/{pub['art']}/html")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/html")
    doc = html.fromstring(r.content)
    tags: dict[str, list[str]] = {}
    for m in doc.xpath("//meta[@name]"):
        tags.setdefault(m.get("name"), []).append(m.get("content"))
    assert tags["citation_title"] == [" ".join(EVIL_TITLE.split())]
    assert tags["citation_author"] == ["Uwase, Amina"] and tags["citation_author_institution"] == [
        "University of Kigali"
    ]
    assert tags["citation_author_orcid"] == ["https://orcid.org/0000-0002-1825-0097"]
    assert tags["citation_journal_title"] and tags["citation_publisher"] == ["University of Kigali"]
    assert (
        tags["citation_volume"] == ["4"] and tags["citation_issue"] == ["2"] and tags["citation_issn"] == ["2049-3630"]
    )
    assert re.fullmatch(r"\d{4}/\d{2}/\d{2}", tags["citation_publication_date"][0])
    assert tags["citation_doi"] == ["10.99999/jeted.4.2.1"]
    assert tags["citation_pdf_url"][0].endswith(f"/public/articles/{pub['art']}/galley/pdf")
    assert tags["citation_abstract_html_url"][0].endswith(f"/public/articles/{pub['art']}/html")
    assert "enterprise" in tags["citation_keywords"][0]
    assert tags["DC.Title"] and doc.xpath("//link[@rel='canonical']/@href")
    assert "Content-Security-Policy" in r.headers and "script-src" not in r.headers["Content-Security-Policy"]


def test_author_supplied_text_cannot_inject_html(app, pub) -> None:
    r = get(app, f"/public/articles/{pub['art']}/html")
    doc = html.fromstring(r.content)
    assert not doc.xpath("//script") and "<script>" not in r.text and "&lt;script&gt;" in r.text
    assert "<b>paragraph</b>" not in r.text  # the abstract is text, not markup


def test_the_page_pdf_and_xml_are_the_frozen_galleys(app, pub, admin) -> None:
    pdf = get(app, f"/public/articles/{pub['art']}/galley/pdf")
    assert (
        pdf.status_code == 200 and pdf.headers["content-type"] == "application/pdf" and pdf.content.startswith(b"%PDF-")
    )
    xml = get(app, f"/public/articles/{pub['art']}/galley/xml")
    assert xml.status_code == 200 and xml.content == JATS
    admin.execute("UPDATE articles SET doi = doi WHERE id = %s", (pub["art"],))
    assert get(app, "/public/articles/00000000-0000-0000-0000-000000000000/galley/pdf").status_code == 404


# ------------------------------------------------------------------ nothing private leaks
def test_public_surfaces_expose_nothing_private(app, pub, admin) -> None:
    paths = [
        "/public/articles",
        f"/public/articles/{pub['art']}",
        f"/public/articles/{pub['art']}/html",
        f"/public/articles/{pub['art']}/cite/bibtex",
        f"/public/articles/{pub['art']}/cite/ris",
        "/public/issues",
        "/oai?verb=ListRecords&metadataPrefix=oai_dc",
        f"/oai?verb=GetRecord&metadataPrefix=oai_dc&identifier=oai:localhost:{pub['art']}",
    ]
    secrets = [
        pub["ms"],
        pub["tracking"],
        pub["author_email"],
        pub["editor_email"],
        "Secret Grant 42",
        "manuscript_id",
        "tracking_no",
        "handling_editor",
        "submitter",
        "scan",
        "storage_key",
    ]
    for p in paths:
        r = get(app, p)
        assert r.status_code == 200, (p, r.status_code)
        for s in secrets:
            if s == "Secret Grant 42" and p.endswith(
                pub["art"]
            ):  # funding is published bibliographic data in the article view
                continue
            assert s not in r.text, f"{s!r} leaked through {p}"
    assert get(app, f"/public/articles/{pub['art']}/galley/pdf").content.count(pub["author_email"].encode()) == 0
    # unauthenticated callers cannot reach anything editorial through the public router
    for p in (f"/manuscripts/{pub['ms']}", f"/manuscripts/{pub['ms']}/production", "/issues", "/admin/doi-deposits"):
        assert get(app, p).status_code == 401


def test_an_unpublished_manuscript_has_no_public_trace(app, admin, author, eic, pub) -> None:
    ms2, editor = to_production(app, admin, author, eic, title="Not yet public")
    galley(editor, ms2)
    assert "Not yet public" not in get(app, "/public/articles").text
    assert "Not yet public" not in get(app, "/oai?verb=ListRecords&metadataPrefix=oai_dc").text
    fid = admin.execute(
        "SELECT id FROM manuscript_files WHERE manuscript_id = %s AND kind = 'galley_pdf'", (ms2,)
    ).fetchone()[0]
    assert get(app, f"/public/articles/{fid}/galley/pdf").status_code == 404  # a file id is not an article id


def test_record_is_a_snapshot_later_edits_do_not_change_it(app, pub, admin) -> None:
    before = get(app, f"/public/articles/{pub['art']}").json()
    admin.execute(
        "UPDATE manuscripts SET title = 'Changed afterwards', abstract = 'Changed' WHERE id = %s", (pub["ms"],)
    )
    admin.execute("UPDATE manuscript_authors SET name = 'Someone Else' WHERE manuscript_id = %s", (pub["ms"],))
    assert get(app, f"/public/articles/{pub['art']}").json() == before


# ------------------------------------------------------------------ listing, search, issues
def test_listing_search_and_issues(app, pub, admin, author, eic) -> None:
    r = get(app, "/public/articles").json()
    assert [a["id"] for a in r["items"]] == [pub["art"]] and r["items"][0]["issue"]["label"] == "Vol. 4, No. 2 (2027)"
    assert get(app, "/public/articles", params={"q": "shocks"}).json()["items"]
    assert get(app, "/public/articles", params={"q": "%%"}).json()["items"] == []  # LIKE wildcards are escaped
    assert get(app, "/public/articles", params={"q": "zzzz"}).json()["items"] == []
    assert get(app, "/public/articles", params={"per_page": 500}).status_code == 422
    assert get(app, "/public/articles/not-a-uuid").status_code == 422
    iss = get(app, "/public/issues").json()["items"]
    assert [i["articles"] for i in iss] == [1] and iss[0]["status"] == "in_preparation"
    assert get(app, "/public/articles", params={"issue": iss[0]["id"]}).json()["items"][0]["id"] == pub["art"]
    other = get(app, "/public/articles", params={"issue": "00000000-0000-0000-0000-000000000000"}).json()
    assert other["items"] == []


def test_public_pages_use_the_journal_header(app, pub) -> None:
    r = anon(app).get(f"/api/v1/public/articles/{pub['art']}", headers={"X-Journal": "NOPE"})
    assert r.status_code == 404


# ------------------------------------------------------------------ citations
def test_bibtex_and_ris_are_well_formed_and_cannot_be_injected(app, pub) -> None:
    bib = get(app, f"/public/articles/{pub['art']}/cite/bibtex")
    assert bib.headers["content-type"].startswith("application/x-bibtex")
    assert bib.text.count("@article{") == 1 and "doi       = {10.99999/jeted.4.2.1}" in bib.text
    assert r"\textbackslash" not in bib.text and "<script>" in bib.text  # text kept; braces/percent escaped
    assert bib.text.rstrip().endswith("}") and "author    = {Uwase, Amina}" in bib.text
    ris = get(app, f"/public/articles/{pub['art']}/cite/ris")
    lines = ris.text.split("\r\n")
    assert (
        lines[0] == "TY  - JOUR" and lines.count("TY  - JOUR") == 1 and lines.count("ER  - ") == 1
    )  # the title's newline did not start a record
    assert "DO  - 10.99999/jeted.4.2.1" in lines and "AU  - Uwase, Amina" in lines
    assert all(re.fullmatch(r"[A-Z0-9]{2}  - .*", ln) for ln in lines if ln)


# ------------------------------------------------------------------ OAI-PMH
def oai(app: object, **q: str) -> etree._Element:
    r = get(app, "/oai", params=q)
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/xml")
    return etree.fromstring(r.content)


def err(root: etree._Element) -> str | None:
    e = root.xpath("//o:error/@code", namespaces=OAI)
    return e[0] if e else None


def test_oai_identify_and_formats(app, pub) -> None:
    r = oai(app, verb="Identify")
    assert r.xpath("//o:protocolVersion/text()", namespaces=OAI) == ["2.0"]
    assert r.xpath("//o:granularity/text()", namespaces=OAI) == ["YYYY-MM-DDThh:mm:ssZ"]
    assert r.xpath("//o:adminEmail/text()", namespaces=OAI) == ["JETED@uok.ac.rw"]
    assert re.fullmatch(
        r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", r.xpath("//o:earliestDatestamp/text()", namespaces=OAI)[0]
    )
    assert oai(app, verb="ListMetadataFormats").xpath("//o:metadataPrefix/text()", namespaces=OAI) == ["oai_dc"]
    assert err(oai(app, verb="ListSets")) == "noSetHierarchy"


def test_oai_records(app, pub) -> None:
    ident = f"oai:localhost:{pub['art']}"
    g = oai(app, verb="GetRecord", metadataPrefix="oai_dc", identifier=ident)
    assert g.xpath("//o:header/o:identifier/text()", namespaces=OAI) == [ident]
    assert g.xpath("//dc:creator/text()", namespaces=OAI) == ["Amina Uwase"]
    assert any("doi.org/10.99999/jeted.4.2.1" in x for x in g.xpath("//dc:identifier/text()", namespaces=OAI))
    assert g.xpath("//dc:rights/text()", namespaces=OAI) == ["https://creativecommons.org/licenses/by/4.0/"]
    lr = oai(app, verb="ListRecords", metadataPrefix="oai_dc")
    assert len(lr.xpath("//o:record", namespaces=OAI)) == 1 and not lr.xpath("//o:resumptionToken", namespaces=OAI)
    li = oai(app, verb="ListIdentifiers", metadataPrefix="oai_dc")
    assert li.xpath("//o:header/o:identifier/text()", namespaces=OAI) == [ident]
    stamp = li.xpath("//o:datestamp/text()", namespaces=OAI)[0]
    day = stamp[:10]
    assert oai(app, verb="ListIdentifiers", metadataPrefix="oai_dc", **{"from": day, "until": day}).xpath(
        "//o:header", namespaces=OAI
    )
    assert err(oai(app, verb="ListIdentifiers", metadataPrefix="oai_dc", **{"from": "2999-01-01"})) == "noRecordsMatch"
    assert err(oai(app, verb="ListIdentifiers", metadataPrefix="oai_dc", until="2000-01-01")) == "noRecordsMatch"


@pytest.mark.parametrize(
    ("query", "code"),
    [
        ({}, "badVerb"),
        ({"verb": "Nope"}, "badVerb"),
        ({"verb": "Identify", "extra": "x"}, "badArgument"),
        ({"verb": "ListRecords"}, "badArgument"),
        ({"verb": "ListRecords", "metadataPrefix": "oai_dc", "from": "yesterday"}, "badArgument"),
        (
            {"verb": "ListRecords", "metadataPrefix": "oai_dc", "from": "2027-01-01", "until": "2027-01-01T00:00:00Z"},
            "badArgument",
        ),
        (
            {"verb": "ListRecords", "metadataPrefix": "oai_dc", "from": "2028-01-01", "until": "2027-01-01"},
            "badArgument",
        ),
        ({"verb": "ListRecords", "metadataPrefix": "marcxml"}, "cannotDisseminateFormat"),
        ({"verb": "ListRecords", "metadataPrefix": "oai_dc", "set": "a"}, "noSetHierarchy"),
        ({"verb": "ListRecords", "resumptionToken": "garbage"}, "badResumptionToken"),
        ({"verb": "ListRecords", "resumptionToken": "e30", "metadataPrefix": "oai_dc"}, "badArgument"),
        ({"verb": "GetRecord", "metadataPrefix": "oai_dc", "identifier": "oai:localhost:nope"}, "idDoesNotExist"),
        ({"verb": "GetRecord", "metadataPrefix": "oai_dc"}, "badArgument"),
        (
            {"verb": "GetRecord", "metadataPrefix": "marcxml", "identifier": "oai:localhost:x"},
            "cannotDisseminateFormat",
        ),
    ],
)
def test_oai_errors(app, pub, query, code) -> None:
    assert err(oai(app, **query)) == code


def test_oai_repeated_argument_is_refused(app, pub) -> None:
    r = get(app, "/oai?verb=Identify&verb=Identify")
    assert err(etree.fromstring(r.content)) == "badArgument"


def test_oai_bad_request_element_has_no_attributes(app, pub) -> None:
    root = oai(app, verb="Bogus")
    assert not root.xpath("//o:request/@*", namespaces=OAI)

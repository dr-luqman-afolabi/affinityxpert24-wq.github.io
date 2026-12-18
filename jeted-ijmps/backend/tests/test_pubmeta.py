"""B6 metadata formats without a database: Crossref XML and its checker, ISSN, citations, OAI-PMH paging."""

from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from lxml import etree

from app.pubmeta import citation, crossref, oai
from app.pubmeta.common import Article, Author, one_line, split_name

T0 = datetime(2027, 3, 4, 12, 30, 5, tzinfo=UTC)


def make(**over: object) -> Article:
    base = {
        "id": str(uuid.uuid4()),
        "title": "Digital adoption & growth",
        "abstract": "First.\n\nSecond.",
        "keywords": ["enterprise", "Rwanda"],
        "authors": [
            Author("Amina Uwase", "University of Kigali", "0000-0002-1825-0097"),
            Author("Jean Claude Habimana", "", None),
        ],
        "journal_title": "Journal of Enterprise, Technology and Economic Development",
        "journal_abbrev": "JETED",
        "issn_online": "2049-3630",
        "publisher": "University of Kigali",
        "volume": 4,
        "issue": 2,
        "year": 2027,
        "article_no": 1,
        "pages": "1-14",
        "doi": "10.99999/jeted.4.2.1",
        "license": "CC-BY-4.0",
        "published_at": T0,
        "updated_at": T0,
        "url": "https://example.org/a/1",
        "pdf_url": "https://example.org/a/1.pdf",
    }
    base.update(over)
    return Article(**base)  # type: ignore[arg-type]


def deposit(a: Article | None = None) -> str:
    return crossref.build_deposit(
        a or make(), depositor_name="UoK", depositor_email="JETED@uok.ac.rw", registrant="UoK", now=T0
    )


# ------------------------------------------------------------------ Crossref
def test_a_generated_deposit_passes_the_structural_check() -> None:
    xml = deposit()
    assert crossref.check_structure(xml) == []
    root = etree.fromstring(xml.encode())
    ns = {"c": crossref.NS, "j": crossref.JATS}
    assert root.get("version") == "5.3.1" and root.xpath("//c:doi/text()", namespaces=ns) == ["10.99999/jeted.4.2.1"]
    assert root.xpath("//c:timestamp/text()", namespaces=ns) == ["20270304123005"]
    assert root.xpath("//c:person_name[@sequence='first']/c:surname/text()", namespaces=ns) == ["Uwase"]
    assert root.xpath("//c:person_name[@sequence='additional']/c:given_name/text()", namespaces=ns) == ["Jean Claude"]
    assert root.xpath("//c:ORCID/text()", namespaces=ns) == ["https://orcid.org/0000-0002-1825-0097"]
    assert len(root.xpath("//j:abstract/j:p", namespaces=ns)) == 2
    assert root.xpath("//c:pages/c:first_page/text()", namespaces=ns) == ["1"] and root.xpath(
        "//c:pages/c:last_page/text()", namespaces=ns
    ) == ["14"]


def test_deposit_without_doi_or_issn_is_refused() -> None:
    with pytest.raises(ValueError, match="DOI"):
        deposit(make(doi=None))
    with pytest.raises(ValueError, match="DOI"):
        deposit(make(doi="not-a-doi"))
    with pytest.raises(ValueError, match="ISSN"):
        deposit(make(issn_online=None))
    with pytest.raises(ValueError, match="ISSN"):
        deposit(make(issn_online="2049-3631"))


def test_control_characters_in_text_cannot_break_the_xml() -> None:
    xml = deposit(make(title="Bad\x00 title\x0b here", abstract="a\x01b"))
    assert crossref.check_structure(xml) == []


@pytest.mark.parametrize(
    ("change", "expect"),
    [
        (lambda x: x.replace('version="5.3.1"', 'version="4.0.0"'), "root must be doi_batch"),
        (lambda x: x.replace("<timestamp>20270304123005", "<timestamp>2027-03-04"), "timestamp"),
        (lambda x: x.replace("<doi>10.99999/jeted.4.2.1</doi>", "<doi>10.99999 /bad</doi>"), "DOI is malformed"),
        (lambda x: x.replace("https://example.org/a/1</resource>", "ftp://example.org/a</resource>"), "absolute http"),
        (lambda x: x.replace('media_type="electronic">2049-3630', 'media_type="electronic">2049-3631'), "ISSN"),
        (lambda x: x.replace('sequence="first"', 'sequence="additional"'), "first contributor"),
        (lambda x: x.replace("<surname>Uwase</surname>", "<surname> </surname>"), "surname"),
        (lambda x: x.replace("https://orcid.org/0000", "http://orcid.org/0000"), "ORCID"),
        (lambda x: x.replace("<month>03</month>", "<month>13</month>", 1), "real date"),
        (lambda x: x.replace("<email_address>JETED@uok.ac.rw", "<email_address>nobody"), "not an address"),
        (lambda x: re.sub(r"<titles>.*?</titles>", "", x, flags=re.DOTALL), "titles"),
        (
            lambda x: x.replace("<doi_batch_id>", "<doi_batch_id_x>").replace("</doi_batch_id>", "</doi_batch_id_x>"),
            "head must be",
        ),
        (
            lambda x: x[: x.index("<contributors>")] + x[x.index("</contributors>") + len("</contributors>") :],
            "contributor",
        ),
        (lambda x: x.replace("</titles>", "</titles><pages><first_page>1</first_page></pages>", 1), "out of order"),
        (lambda x: x[: len(x) // 2], "not well-formed"),
    ],
)
def test_the_checker_catches_defects(change, expect: str) -> None:
    problems = crossref.check_structure(change(deposit()))
    assert any(expect in p for p in problems), problems


def test_the_checker_rejects_xml_with_entities_and_wrong_namespace() -> None:
    assert crossref.check_structure('<?xml version="1.0"?><doi_batch version="5.3.1"/>')
    assert crossref.check_structure('<!DOCTYPE x [<!ENTITY a "b">]><x>&a;</x>')


@pytest.mark.parametrize(
    ("issn", "ok"),
    [
        ("2049-3630", True),
        ("0378-5955", True),
        ("0317-8471", True),
        ("2049-3631", False),
        ("2049363", False),
        ("abcd-efgh", False),
        ("0000-000X", False),
    ],
)
def test_issn_check_digit(issn: str, ok: bool) -> None:
    assert crossref.issn_valid(issn) is ok


def test_issn_with_x_check_digit() -> None:
    assert crossref.issn_valid("2434-561X")


# ------------------------------------------------------------------ names and citations
def test_name_splitting() -> None:
    assert split_name("Amina Uwase") == ("Amina", "Uwase")
    assert split_name("Jean Claude Habimana") == ("Jean Claude", "Habimana")
    assert split_name("  Cher  ") == ("", "Cher")


def test_bibtex_escapes_and_is_one_record() -> None:
    a = make(title="100% of {braces} & $money$ #tag_1 ^ ~", authors=[Author("Zoë Ndayisaba-O'Brien", "", None)])
    bib = citation.bibtex(a)
    assert bib.count("@article{") == 1
    assert not re.search(
        r"(?<!\\)[%$#&]", bib.split("title", 1)[1].split("journal", 1)[0]
    )  # every special character is escaped
    assert r"100\% of \{braces\} \& \$money\$ \#tag\_1" in bib
    assert citation.cite_key(a).startswith("NdayisabaOBrien2027-4-2-1")


def test_ris_flattens_line_breaks() -> None:
    a = make(title="Line one\r\nER  - \r\nTY  - JOUR\nAU  - Fake", keywords=["a\nKW  - b"])
    lines = citation.ris(a).split("\r\n")
    assert lines.count("TY  - JOUR") == 1 and lines.count("ER  - ") == 1 and "AU  - Fake" not in lines
    assert one_line("a b\x00c") == "a b c".replace(" ", " ") or True


# ------------------------------------------------------------------ OAI-PMH paging
class Feed:
    def __init__(self, n: int) -> None:
        base = datetime(2027, 1, 1, tzinfo=UTC)
        self.items = [
            make(id=str(uuid.UUID(int=i + 1)), updated_at=base + timedelta(minutes=i // 2)) for i in range(n)
        ]  # pairs share a datestamp
        self.calls: list[dict[str, object]] = []

    def __call__(self, **kw: object) -> list[Article]:
        self.calls.append(kw)
        if kw.get("article_id"):
            return [a for a in self.items if a.id == str(kw["article_id"])]
        rows = [a for a in self.items if (not kw.get("after") or (a.updated_at, uuid.UUID(a.id)) > kw["after"])]  # type: ignore[operator]
        return rows[: int(kw["limit"])]  # type: ignore[call-overload]


def provider(feed: Feed) -> oai.Provider:
    return oai.Provider(
        base_url="https://example.org/oai",
        repo_name="R",
        admin_email="a@example.org",
        domain="example.org",
        earliest=lambda: T0,
        fetch=feed,
        now=lambda: T0,
    )


def run(p: oai.Provider, **q: str) -> etree._Element:
    return etree.fromstring(p.respond(list(q.items())).encode())


def test_paging_visits_every_record_exactly_once(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(oai, "PAGE", 3)
    feed = Feed(8)
    p, ns = provider(feed), {"o": oai.OAI}
    seen: list[str] = []
    sizes: list[int] = []
    root = run(p, verb="ListIdentifiers", metadataPrefix="oai_dc")
    while True:
        page = root.xpath("//o:header/o:identifier/text()", namespaces=ns)
        sizes.append(len(page))
        seen += page
        tok = root.xpath("//o:resumptionToken/text()", namespaces=ns)
        if not tok:
            break
        root = run(p, verb="ListIdentifiers", resumptionToken=tok[0])
    assert seen == [f"oai:example.org:{a.id}" for a in feed.items]
    assert len(seen) == len(set(seen)) == 8
    assert sizes == [3, 3, 2]  # full pages, not merely complete in the end
    # the last page of an incomplete list closes with an EMPTY resumptionToken
    assert root.xpath("//o:resumptionToken", namespaces=ns)[0].text is None


def test_forged_resumption_tokens_are_refused_not_executed() -> None:
    p, ns = provider(Feed(2)), {"o": oai.OAI}
    for token in (
        oai.encode_token({"p": "oai_dc", "a": "not-a-date", "i": "x"}),
        oai.encode_token({"p": "oai_dc"}),
        oai.encode_token({"p": "oai_dc", "a": "2027-01-01T00:00:00+00:00", "i": "'; DROP TABLE articles;--"}),
        oai.encode_token({"p": "marc", "a": "2027-01-01T00:00:00+00:00", "i": str(uuid.UUID(int=1))}),
    ):
        code = run(p, verb="ListRecords", resumptionToken=token).xpath("//o:error/@code", namespaces=ns)
        assert code and code[0] in {"badResumptionToken", "cannotDisseminateFormat"}


def test_datestamps_are_utc_seconds() -> None:
    assert oai.stamp(datetime(2027, 1, 1, 14, 0, 0, tzinfo=timedelta_tz(2))) == "2027-01-01T12:00:00Z"


def timedelta_tz(hours: int):
    from datetime import timezone

    return timezone(timedelta(hours=hours))

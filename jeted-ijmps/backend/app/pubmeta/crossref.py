"""Crossref deposit XML (journal article, schema 5.3.1) and a structural checker.

HONEST LIMIT: the official XSD could not be downloaded in the build environment (crossref.org is not reachable there), so this
module has NOT been validated against it. `check_structure` verifies what the documented schema requires of this record type
(namespaces, element order, required fields, DOI/ISSN/ORCID formats). `validate_against_xsd` runs the real schema as soon as
the file is supplied (`python -m app.cli validate-crossref --xsd crossref5.3.1.xsd`); until the University has done that, treat the
XML as "structurally checked", not "validated".
"""

from __future__ import annotations

import hashlib
import re
from datetime import UTC, datetime
from pathlib import Path

from lxml import etree

from app import ror
from app.pubmeta.common import ORCID_RE, Article, paragraphs, split_name, xml_safe

VERSION = "5.3.1"
NS = f"http://www.crossref.org/schema/{VERSION}"
JATS = "http://www.ncbi.nlm.nih.gov/JATS1"
AI = "http://www.crossref.org/AccessIndicators.xsd"
XSI = "http://www.w3.org/2001/XMLSchema-instance"
SCHEMA_LOCATION = f"{NS} https://www.crossref.org/schemas/crossref{VERSION}.xsd"
DOI_RE = re.compile(r"^10\.\d{4,9}/[A-Za-z0-9._;()/:-]+$")
ISSN_RE = re.compile(r"^\d{4}-\d{3}[\dX]$")


def issn_valid(issn: str) -> bool:
    """Format and ISO 3297 check digit."""
    if not ISSN_RE.fullmatch(issn):
        return False
    digits = issn.replace("-", "")
    total = sum(int(c) * w for c, w in zip(digits[:7], range(8, 1, -1), strict=True))
    check = (11 - total % 11) % 11
    return digits[7] == ("X" if check == 10 else str(check))


def _q(ns: str, tag: str) -> str:
    return f"{{{ns}}}{tag}"


def _sub(parent: etree._Element, tag: str, text: str | None = None, ns: str = NS, **attrs: str) -> etree._Element:
    el = etree.SubElement(parent, _q(ns, tag), attrs)
    if text is not None:
        el.text = xml_safe(text)
    return el


def _date(parent: etree._Element, when: datetime, media: str = "online") -> None:
    d = _sub(parent, "publication_date", media_type=media)
    _sub(d, "month", f"{when.month:02d}")
    _sub(d, "day", f"{when.day:02d}")
    _sub(d, "year", str(when.year))


def build_deposit(
    a: Article, *, depositor_name: str, depositor_email: str, registrant: str, now: datetime | None = None
) -> str:
    if not a.doi or not DOI_RE.fullmatch(a.doi):
        raise ValueError("a valid DOI is required")
    if not a.issn_online or not issn_valid(a.issn_online):
        raise ValueError("a valid electronic ISSN is required")
    now = (now or datetime.now(UTC)).astimezone(UTC)
    root = etree.Element(
        _q(NS, "doi_batch"),
        {"version": VERSION, _q(XSI, "schemaLocation"): SCHEMA_LOCATION},
        nsmap={None: NS, "xsi": XSI, "jats": JATS, "ai": AI},  # type: ignore[dict-item]
    )
    head = _sub(root, "head")
    _sub(head, "doi_batch_id", f"jeted-{a.id}")
    _sub(head, "timestamp", now.strftime("%Y%m%d%H%M%S"))
    dep = _sub(head, "depositor")
    _sub(dep, "depositor_name", depositor_name)
    _sub(dep, "email_address", depositor_email)
    _sub(head, "registrant", registrant)

    journal = _sub(_sub(root, "body"), "journal")
    meta = _sub(journal, "journal_metadata", language="en")
    _sub(meta, "full_title", a.journal_title)
    if a.journal_abbrev:
        _sub(meta, "abbrev_title", a.journal_abbrev)
    _sub(meta, "issn", a.issn_online, media_type="electronic")

    issue = _sub(journal, "journal_issue")
    _date(issue, a.published_at)
    _sub(_sub(issue, "journal_volume"), "volume", str(a.volume))
    _sub(issue, "issue", str(a.issue))

    art = _sub(journal, "journal_article", publication_type="full_text", language="en")
    _sub(_sub(art, "titles"), "title", a.title)
    people = _sub(art, "contributors")
    for i, au in enumerate(a.authors):
        given, surname = split_name(au.name)
        p = _sub(people, "person_name", sequence="first" if i == 0 else "additional", contributor_role="author")
        if given:
            _sub(p, "given_name", given)
        _sub(p, "surname", surname)
        if au.affiliation:
            inst = _sub(_sub(p, "affiliations"), "institution")
            _sub(inst, "institution_name", au.affiliation)
            if au.ror_id:
                _sub(inst, "institution_id", ror.url(au.ror_id), type="ror")
        if au.orcid and ORCID_RE.fullmatch(au.orcid):
            _sub(p, "ORCID", f"https://orcid.org/{au.orcid}")
    abstract = _sub(art, "abstract", ns=JATS)
    for para in paragraphs(a.abstract):
        _sub(abstract, "p", para, ns=JATS)
    _date(art, a.published_at)
    if a.pages:
        first, _, last = a.pages.partition("-")
        pg = _sub(art, "pages")
        _sub(pg, "first_page", first)
        if last:
            _sub(pg, "last_page", last)
    if a.license_url:
        prog = _sub(art, "program", ns=AI, name="AccessIndicators")
        lic = _sub(prog, "license_ref", a.license_url, ns=AI, applies_to="vor")
        lic.set("start_date", a.published_at.strftime("%Y-%m-%d"))
    data = _sub(art, "doi_data")
    _sub(data, "doi", a.doi)
    _sub(data, "resource", a.url)
    return bytes(etree.tostring(root, xml_declaration=True, encoding="UTF-8", pretty_print=True)).decode()


def sha256(xml: str) -> str:
    return hashlib.sha256(xml.encode()).hexdigest()


# ---------------------------------------------------------------- checking
_ARTICLE_ORDER = [
    _q(NS, "titles"),
    _q(NS, "contributors"),
    _q(JATS, "abstract"),
    _q(NS, "publication_date"),
    _q(NS, "pages"),
    _q(AI, "program"),
    _q(NS, "doi_data"),
]


def _names(el: etree._Element) -> list[str]:
    return [c.tag for c in el if isinstance(c.tag, str)]


def check_structure(xml: str | bytes) -> list[str]:
    """Problems found (empty list = nothing wrong with what we check). NOT a substitute for the official XSD."""
    data = xml.encode() if isinstance(xml, str) else xml
    try:
        root = etree.fromstring(data, etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False))
    except etree.XMLSyntaxError as exc:
        return [f"not well-formed XML: {exc}"]
    bad: list[str] = []
    if root.tag != _q(NS, "doi_batch") or root.get("version") != VERSION:
        return [f"root must be doi_batch version {VERSION} in namespace {NS}"]
    if _names(root) != [_q(NS, "head"), _q(NS, "body")]:
        return ["doi_batch must contain head then body"]
    head, body = root
    if _names(head) != [_q(NS, t) for t in ("doi_batch_id", "timestamp", "depositor", "registrant")]:
        bad.append("head must be doi_batch_id, timestamp, depositor, registrant (in that order)")
    ts = head.findtext(_q(NS, "timestamp")) or ""
    if not re.fullmatch(r"\d{14}", ts):
        bad.append("timestamp must be YYYYMMDDhhmmss")
    dep = head.find(_q(NS, "depositor"))
    if dep is None or _names(dep) != [_q(NS, "depositor_name"), _q(NS, "email_address")]:
        bad.append("depositor needs depositor_name and email_address")
    elif "@" not in (dep.findtext(_q(NS, "email_address")) or ""):
        bad.append("depositor email_address is not an address")
    journals = body.findall(_q(NS, "journal"))
    if len(journals) != 1 or len(body) != 1:
        return [*bad, "body must hold exactly one journal"]
    j = journals[0]
    if _names(j) != [_q(NS, "journal_metadata"), _q(NS, "journal_issue"), _q(NS, "journal_article")]:
        return [*bad, "journal must be journal_metadata, journal_issue, journal_article"]
    meta, issue, art = j
    if not (meta.findtext(_q(NS, "full_title")) or "").strip():
        bad.append("journal_metadata needs a full_title")
    issn = meta.find(_q(NS, "issn"))
    if issn is None or issn.get("media_type") != "electronic" or not issn_valid((issn.text or "").strip()):
        bad.append("journal_metadata needs a valid electronic ISSN")
    if _names(issue) != [_q(NS, "publication_date"), _q(NS, "journal_volume"), _q(NS, "issue")]:
        bad.append("journal_issue must be publication_date, journal_volume, issue")
    for d in (issue.find(_q(NS, "publication_date")), art.find(_q(NS, "publication_date"))):
        if d is None or _names(d) != [_q(NS, "month"), _q(NS, "day"), _q(NS, "year")]:
            bad.append("publication_date must be month, day, year")
            continue
        try:
            datetime(int(d[2].text or 0), int(d[0].text or 0), int(d[1].text or 0))
        except ValueError:
            bad.append("publication_date is not a real date")
    names = _names(art)
    order = [n for n in names]
    if any(n not in _ARTICLE_ORDER for n in order) or order != [n for n in _ARTICLE_ORDER if n in order]:
        bad.append("journal_article children are missing, unknown or out of order")
    for needed in (_q(NS, "titles"), _q(NS, "doi_data"), _q(NS, "publication_date")):
        if needed not in names:
            bad.append(f"journal_article needs {etree.QName(needed).localname}")
    if not (art.findtext(f"{_q(NS, 'titles')}/{_q(NS, 'title')}") or "").strip():
        bad.append("the article needs a title")
    people = art.find(_q(NS, "contributors"))
    persons = [] if people is None else people.findall(_q(NS, "person_name"))
    if not persons:
        bad.append("at least one contributor is required")
    for i, p in enumerate(persons):
        if p.get("sequence") != ("first" if i == 0 else "additional") or p.get("contributor_role") != "author":
            bad.append("the first contributor must be sequence=first, the others additional, all role author")
        if not (p.findtext(_q(NS, "surname")) or "").strip():
            bad.append("every person needs a surname")
        kids = _names(p)
        want = [t for t in ("given_name", "surname", "affiliations", "ORCID") if _q(NS, t) in kids]
        if kids != [_q(NS, t) for t in want]:
            bad.append("person_name children out of order (given_name, surname, affiliations, ORCID)")
        for iid in p.iter(_q(NS, "institution_id")):
            if iid.get("type") != "ror" or ror.normalise(iid.text or "") is None:
                bad.append("institution_id must be type ror and a valid ROR id")
        orcid = p.findtext(_q(NS, "ORCID"))
        if orcid is not None and not (orcid.startswith("https://orcid.org/") and ORCID_RE.fullmatch(orcid[18:])):
            bad.append("ORCID must be a full https://orcid.org/ URL")
    dd = art.find(_q(NS, "doi_data"))
    if dd is not None:
        doi, res = dd.findtext(_q(NS, "doi")) or "", dd.findtext(_q(NS, "resource")) or ""
        if _names(dd) != [_q(NS, "doi"), _q(NS, "resource")]:
            bad.append("doi_data must be doi then resource")
        if not DOI_RE.fullmatch(doi):
            bad.append("the DOI is malformed")
        if not re.match(r"^https?://[^\s]+$", res):
            bad.append("the resource must be an absolute http(s) URL")
    return bad


def validate_against_xsd(xml: str | bytes, xsd_path: Path) -> list[str]:
    """Validate against the OFFICIAL schema file (and the schemas it imports, which must sit next to it)."""
    schema = etree.XMLSchema(etree.parse(str(xsd_path)))
    doc = etree.fromstring(xml.encode() if isinstance(xml, str) else xml)
    if schema.validate(doc):
        return []
    return [f"line {e.line}: {e.message}" for e in schema.error_log]  # type: ignore[attr-defined]

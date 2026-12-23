"""OAI-PMH 2.0 data provider (read-only): Identify, ListMetadataFormats, ListSets, ListIdentifiers, ListRecords, GetRecord.

Format: oai_dc only. One set-less repository. Datestamps are the article's `updated_at` (UTC, second granularity).
Paging uses a keyset cursor (updated_at, id) carried in an opaque resumption token. Protocol errors are answered with HTTP 200 and an
<error> element, as the specification requires. HONEST LIMIT: not validated against the official OAI-PMH XSD (host not reachable
in the build environment); the response structure is covered by tests written from the specification.
"""

from __future__ import annotations

import base64
import json
import re
import uuid
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta

from lxml import etree

from app.pubmeta.common import Article, one_line, xml_safe

OAI = "http://www.openarchives.org/OAI/2.0/"
OAI_DC = "http://www.openarchives.org/OAI/2.0/oai_dc/"
DC = "http://purl.org/dc/elements/1.1/"
XSI = "http://www.w3.org/2001/XMLSchema-instance"
PAGE = 50
VERBS = {
    "Identify": (set(), set()),
    "ListMetadataFormats": (set(), {"identifier"}),
    "ListSets": (set(), {"resumptionToken"}),
    "ListIdentifiers": ({"metadataPrefix"}, {"from", "until", "set", "resumptionToken"}),
    "ListRecords": ({"metadataPrefix"}, {"from", "until", "set", "resumptionToken"}),
    "GetRecord": ({"identifier", "metadataPrefix"}, set()),
}
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DATETIME = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")


class OaiError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code, self.message = code, message


def stamp(d: datetime) -> str:
    return d.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_date(value: str, *, upper: bool) -> tuple[datetime, str]:
    try:
        if _DATE.fullmatch(value):
            d = datetime.strptime(value, "%Y-%m-%d").replace(tzinfo=UTC)
            return (d + timedelta(days=1) - timedelta(seconds=1) if upper else d), "day"
        if _DATETIME.fullmatch(value):
            return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC), "second"
    except ValueError:
        pass
    raise OaiError("badArgument", f"'{value}' is not a valid date (use YYYY-MM-DD or YYYY-MM-DDThh:mm:ssZ).")


def encode_token(state: dict[str, str]) -> str:
    return base64.urlsafe_b64encode(json.dumps(state, separators=(",", ":")).encode()).decode().rstrip("=")


def decode_token(token: str) -> dict[str, str]:
    try:
        raw = json.loads(base64.urlsafe_b64decode(token + "=" * (-len(token) % 4)))
        if not isinstance(raw, dict) or not all(isinstance(v, str) for v in raw.values()):
            raise ValueError
        return {str(k): v for k, v in raw.items()}
    except (ValueError, json.JSONDecodeError) as exc:
        raise OaiError("badResumptionToken", "The resumption token is invalid or has expired.") from exc


def _el(parent: etree._Element, tag: str, text: str | None = None, ns: str = OAI, **attrs: str) -> etree._Element:
    e = etree.SubElement(parent, f"{{{ns}}}{tag}", attrs)
    if text is not None:
        e.text = xml_safe(text)
    return e


def _dc(a: Article, parent: etree._Element) -> None:
    md = _el(parent, "metadata")
    root = etree.SubElement(
        md,
        f"{{{OAI_DC}}}dc",
        {f"{{{XSI}}}schemaLocation": f"{OAI_DC} http://www.openarchives.org/OAI/2.0/oai_dc.xsd"},
        nsmap={"oai_dc": OAI_DC, "dc": DC, "xsi": XSI},
    )

    def add(t: str, v: str) -> None:
        _el(root, t, one_line(v), DC)

    add("title", a.title)
    for au in a.authors:
        add("creator", au.name)
    for k in a.keywords:
        add("subject", k)
    _el(root, "description", xml_safe(a.abstract), DC)
    add("publisher", a.publisher)
    add("date", f"{a.published_at:%Y-%m-%d}")
    add("type", "Text")
    add("type", "info:eu-repo/semantics/article")
    add("format", "application/pdf")
    add("identifier", a.url)
    if a.doi_url:
        add("identifier", a.doi_url)
    add("source", f"{a.journal_title}; Vol. {a.volume}, No. {a.issue} ({a.year})")
    add("language", "en")
    if a.license_url:
        add("rights", a.license_url)


def _header(a: Article, parent: etree._Element, ident: str) -> None:
    h = _el(parent, "header")
    _el(h, "identifier", ident)
    _el(h, "datestamp", stamp(a.updated_at))


class Provider:
    def __init__(
        self,
        *,
        base_url: str,
        repo_name: str,
        admin_email: str,
        domain: str,
        earliest: Callable[[], datetime | None],
        fetch: Callable[..., Sequence[Article]],
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.base_url, self.repo_name, self.admin_email, self.domain = base_url, repo_name, admin_email, domain
        self.earliest, self.fetch, self.now = earliest, fetch, now

    def ident(self, a: Article) -> str:
        return f"oai:{self.domain}:{a.id}"

    # ------------------------------------------------------------ envelope
    def respond(self, params: list[tuple[str, str]]) -> str:
        root = etree.Element(
            f"{{{OAI}}}OAI-PMH",
            {f"{{{XSI}}}schemaLocation": f"{OAI} http://www.openarchives.org/OAI/2.0/OAI-PMH.xsd"},
            nsmap={None: OAI, "xsi": XSI},  # type: ignore[dict-item]
        )
        _el(root, "responseDate", stamp(self.now()))
        req = _el(root, "request", self.base_url)
        try:
            verb, args = self._check(params)
            if verb:
                req.set("verb", verb)
                for k, v in args.items():
                    req.set(k, v)
            getattr(self, "_" + verb)(root, args)
        except OaiError as exc:
            # on badVerb / badArgument the request element carries no attributes
            if exc.code in {"badVerb", "badArgument"}:
                for name in [str(n) for n in req.attrib]:
                    del req.attrib[name]
            _el(root, "error", exc.message, code=exc.code)
        return bytes(etree.tostring(root, xml_declaration=True, encoding="UTF-8", pretty_print=True)).decode()

    def _check(self, params: list[tuple[str, str]]) -> tuple[str, dict[str, str]]:
        keys = [k for k, _ in params]
        if len(set(keys)) != len(keys):
            raise OaiError("badArgument", "An argument was repeated.")
        args = dict(params)
        verb = args.pop("verb", "")
        if verb not in VERBS:
            raise OaiError("badVerb", "The verb is missing or not supported.")
        required, optional = VERBS[verb]
        if "resumptionToken" in args:
            if set(args) != {"resumptionToken"}:
                raise OaiError("badArgument", "resumptionToken is an exclusive argument.")
            return verb, args
        unknown = set(args) - required - optional
        if unknown:
            raise OaiError("badArgument", f"Illegal argument(s): {', '.join(sorted(unknown))}.")
        missing = required - set(args)
        if missing:
            raise OaiError("badArgument", f"Missing required argument(s): {', '.join(sorted(missing))}.")
        return verb, args

    # ------------------------------------------------------------ verbs
    def _Identify(self, root: etree._Element, _: dict[str, str]) -> None:
        e = _el(root, "Identify")
        _el(e, "repositoryName", self.repo_name)
        _el(e, "baseURL", self.base_url)
        _el(e, "protocolVersion", "2.0")
        _el(e, "adminEmail", self.admin_email)
        first = self.earliest()
        _el(e, "earliestDatestamp", stamp(first) if first else "1970-01-01T00:00:00Z")
        _el(e, "deletedRecord", "no")
        _el(e, "granularity", "YYYY-MM-DDThh:mm:ssZ")

    def _ListMetadataFormats(self, root: etree._Element, args: dict[str, str]) -> None:
        if "identifier" in args and not self._by_identifier(args["identifier"]):
            raise OaiError("idDoesNotExist", "No such record.")
        f = _el(_el(root, "ListMetadataFormats"), "metadataFormat")
        _el(f, "metadataPrefix", "oai_dc")
        _el(f, "schema", "http://www.openarchives.org/OAI/2.0/oai_dc.xsd")
        _el(f, "metadataNamespace", OAI_DC)

    def _ListSets(self, root: etree._Element, args: dict[str, str]) -> None:
        if "resumptionToken" in args:
            raise OaiError("badResumptionToken", "This repository has no resumption tokens for ListSets.")
        raise OaiError("noSetHierarchy", "This repository does not support sets.")

    def _by_identifier(self, ident: str) -> Article | None:
        m = re.fullmatch(rf"oai:{re.escape(self.domain)}:([0-9a-f-]{{36}})", ident)
        if not m:
            return None
        try:
            found = self.fetch(article_id=uuid.UUID(m.group(1)), limit=1)
        except ValueError:
            return None
        return found[0] if found else None

    def _GetRecord(self, root: etree._Element, args: dict[str, str]) -> None:
        if args["metadataPrefix"] != "oai_dc":
            raise OaiError("cannotDisseminateFormat", "Only oai_dc is available.")
        a = self._by_identifier(args["identifier"])
        if a is None:
            raise OaiError("idDoesNotExist", "No such record.")
        rec = _el(_el(root, "GetRecord"), "record")
        _header(a, rec, self.ident(a))
        _dc(a, rec)

    def _list(self, root: etree._Element, args: dict[str, str], verb: str) -> None:
        if "resumptionToken" in args:
            state = decode_token(args["resumptionToken"])
            if not {"p", "a", "i"} <= set(state):
                raise OaiError("badResumptionToken", "The resumption token is invalid or has expired.")
        else:
            state = {"p": args["metadataPrefix"]}
            if "set" in args:
                raise OaiError("noSetHierarchy", "This repository does not support sets.")
            frm = until = None
            gran = set()
            if "from" in args:
                frm, g = _parse_date(args["from"], upper=False)
                gran.add(g)
                state["f"] = frm.isoformat()
            if "until" in args:
                until, g = _parse_date(args["until"], upper=True)
                gran.add(g)
                state["u"] = until.isoformat()
            if len(gran) > 1:
                raise OaiError("badArgument", "from and until must have the same granularity.")
            if frm and until and frm > until:
                raise OaiError("badArgument", "from is later than until.")
        if state["p"] != "oai_dc":
            raise OaiError("cannotDisseminateFormat", "Only oai_dc is available.")
        after = None
        if "a" in state:
            try:
                after = (datetime.fromisoformat(state["a"]), uuid.UUID(state["i"]))
            except ValueError as exc:
                raise OaiError("badResumptionToken", "The resumption token is invalid or has expired.") from exc
        try:
            frm_d = datetime.fromisoformat(state["f"]) if "f" in state else None
            until_d = datetime.fromisoformat(state["u"]) if "u" in state else None
        except ValueError as exc:
            raise OaiError("badResumptionToken", "The resumption token is invalid or has expired.") from exc
        rows = list(self.fetch(order="feed", frm=frm_d, until=until_d, after=after, limit=PAGE + 1))
        if not rows:
            raise OaiError("noRecordsMatch", "No records match.")
        more, rows = len(rows) > PAGE, rows[:PAGE]
        out = _el(root, verb)
        for a in rows:
            if verb == "ListRecords":
                rec = _el(out, "record")
                _header(a, rec, self.ident(a))
                _dc(a, rec)
            else:
                _header(a, out, self.ident(a))
        if more:
            nxt = {**state, "a": rows[-1].updated_at.isoformat(), "i": rows[-1].id}
            _el(out, "resumptionToken", encode_token(nxt))
        elif "a" in state:
            _el(out, "resumptionToken", "")  # an empty token marks the end of an incomplete list

    def _ListIdentifiers(self, root: etree._Element, args: dict[str, str]) -> None:
        self._list(root, args, "ListIdentifiers")

    def _ListRecords(self, root: etree._Element, args: dict[str, str]) -> None:
        self._list(root, args, "ListRecords")

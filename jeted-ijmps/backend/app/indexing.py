"""Indexing readiness: what the system can honestly say about the journal's standing against each index's published requirements.

* The per-index checklists are DATA, exported from the prototype into policy.json (`indexing`), so the prototype and this module
  evaluate the same criteria. They are summarised from public guidance and must be re-checked against each index's own page.
* Facts come from what the system holds (articles, deposits, issues, reviews, journal settings) plus statements a person has
  confirmed. A fact the system cannot see is `None`, which is reported as unknown, never as met.
* Nothing here contacts an index, Crossref or any other website. The best verdict is "ready to apply"; only the index decides.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlparse

from lxml import etree
from sqlalchemy import Connection, text

from app import publication
from app.config import Settings
from app.policy import Policy
from app.pubmeta import landing
from app.pubmeta.oai import Provider

MONTH_DAYS = 30.44
MANUAL_FACTS = (
    "peer_review_public",
    "ethics_public",
    "apc_stated",
    "english_abstracts",
    "ajol_permissions",
    "african_published",
    "repec_archive",
)
VERDICT_TEXT = {
    "gaps": "Not ready: gaps to close",
    "confirm": "Nothing failing; items to confirm",
    "ready": "Ready to apply (re-check the official criteria first)",
}
ISSN_RE = re.compile(r"^\d{4}-\d{3}[\dX]$")


def evaluate(c: dict[str, Any], facts: dict[str, Any]) -> dict[str, Any]:
    """One criterion against the facts. Mirrors J.evalCriterion in the prototype."""
    if c.get("external"):
        return {"status": "not_connected", "shown": "not connected"}
    v = facts.get(c["fact"])
    if v is None:
        return {"status": "unknown", "shown": "needs a person to confirm" if c.get("manual") else "no data yet"}
    ok = v >= c["value"] if c["op"] == "gte" else v is True
    if isinstance(v, bool):
        shown = "yes" if v else "no"
    elif isinstance(v, int | float):
        shown = f"{round(v * 100)}%" if c["fact"].endswith("_share") else str(round(v) if float(v).is_integer() else v)
    else:
        shown = str(v)
    return {"status": "met" if ok else "not_met", "shown": shown}


def verdict(statuses: list[str]) -> str:
    if "not_met" in statuses:
        return "gaps"
    if "unknown" in statuses or "not_connected" in statuses:
        return "confirm"
    return "ready"


def track_record(research_articles: int, first: datetime | None, now: datetime) -> bool | None:
    """The DOAJ entry rule as the concept note states it: more than a year of publishing, or at least ten research articles.
    Unknown (None) until something is published."""
    if first is None:
        return None
    return research_articles >= 10 or (now - first).days / MONTH_DAYS > 12


def _cfg(journal: Any) -> dict[str, Any]:
    return (journal.settings or {}).get("indexing") or {}


def facts(
    conn: Connection, settings: Settings, policy: Policy, journal: Any, now: datetime | None = None
) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    jid = journal.id
    pub = publication.publication_settings(journal)
    cfg = _cfg(journal)
    manual = cfg.get("facts") or {}
    arts = publication.load_articles(conn, settings, jid, limit=100000)
    n = len(arts)

    def share(ok: int) -> float | None:
        return ok / n if n else None

    complete = sum(
        1 for a in arts if len(a.abstract) >= 50 and len(a.keywords) >= 3 and all(x.affiliation for x in a.authors)
    )
    authors = [x for a in arts for x in a.authors]
    with_country = [x.country for x in authors if x.country]
    home = policy.home_country
    research = sum(1 for a in arts if policy.article_types.get(str(a.extra.get("article_type")), False))
    registered = conn.execute(
        text(
            "SELECT count(DISTINCT d.article_id) FROM doi_deposits d JOIN articles a ON a.id = d.article_id "
            "WHERE a.journal_id = :j AND d.status = 'succeeded'"
        ),
        {"j": jid},
    ).scalar_one()
    failed = conn.execute(
        text(
            "SELECT count(DISTINCT d.article_id) FROM doi_deposits d JOIN articles a ON a.id = d.article_id "
            "WHERE a.journal_id = :j AND d.status = 'failed'"
        ),
        {"j": jid},
    ).scalar_one()
    prepared = conn.execute(
        text(
            "SELECT count(DISTINCT d.article_id) FROM doi_deposits d JOIN articles a ON a.id = d.article_id WHERE a.journal_id = :j"
        ),
        {"j": jid},
    ).scalar_one()
    landing_ok = sum(
        1
        for a in arts
        if {"citation_title", "citation_author", "citation_publication_date", "citation_pdf_url"}
        <= {k for k, _ in landing.scholar_tags(a)}
    )
    first = min((a.published_at for a in arts), default=None)
    per_year = int(cfg.get("issues_per_year") or 0)
    issues_12m = conn.execute(
        text("SELECT count(*) FROM issues WHERE journal_id = :j AND status = 'published' AND published_at >= :t"),
        {"j": jid, "t": now - timedelta(days=365)},
    ).scalar_one()
    board = cfg.get("board") or []
    inst = {(b.get("affiliation") or "").strip().lower() for b in board} - {""}
    countries = {(b.get("country") or "").strip().lower() for b in board} - {""}
    least = conn.execute(
        text(
            "SELECT min(c) FROM (SELECT count(ra.id) FILTER (WHERE ra.status = 'submitted' AND ra.round = 1) AS c "
            "FROM manuscripts m JOIN editorial_decisions d ON d.manuscript_id = m.id AND d.round = 1 "
            "LEFT JOIN review_assignments ra ON ra.manuscript_id = m.id WHERE m.journal_id = :j GROUP BY m.id) t"
        ),
        {"j": jid},
    ).scalar_one()
    days = [
        float(r[0])
        for r in conn.execute(
            text(
                "SELECT extract(epoch FROM (min(d.decided_at) - m.received_at)) / 86400 FROM manuscripts m "
                "JOIN editorial_decisions d ON d.manuscript_id = m.id WHERE m.journal_id = :j AND m.received_at IS NOT NULL "
                "GROUP BY m.id, m.received_at"
            ),
            {"j": jid},
        )
    ]
    days.sort()
    median = (
        None
        if len(days) < 5
        else (days[len(days) // 2] if len(days) % 2 else (days[len(days) // 2 - 1] + days[len(days) // 2]) / 2)
    )
    return {
        "issn_online": bool(pub["issn_online"] and ISSN_RE.match(str(pub["issn_online"]))),
        "doi_prefix_set": bool(pub["doi_prefix"]),
        "published_count": n,
        "doi_share": share(sum(1 for a in arts if a.doi)),
        "doi_deposit_success": share(int(registered)),
        "doi_deposits_prepared": int(prepared),
        "doi_deposits_failed": int(failed),
        "open_license_share": share(sum(1 for a in arts if str(a.license).upper().startswith("CC"))),
        "landing_ok_share": share(landing_ok),
        "oai_ok": _oai_ok(conn, settings, journal, arts) if n else None,
        "metadata_complete_share": share(complete),
        "orcid_share": (sum(1 for x in authors if x.orcid) / len(authors)) if authors else None,
        "ror_share": (sum(1 for x in authors if x.ror_id) / len(authors)) if authors else None,
        "research_articles": research,
        "doaj_track_record": track_record(research, first, now),
        "author_count": len(authors),
        "author_country_share": (len(with_country) / len(authors)) if authors else None,
        "author_countries": len(set(with_country)) or None,
        "intl_author_share": (sum(1 for c in with_country if c != home) / len(with_country)) if with_country else None,
        "history_months": None if first is None else int((now - first).days / MONTH_DAYS),
        "regularity_ok": (issues_12m >= per_year) if per_year else None,
        "issues_last_12m": int(issues_12m),
        "board_size": len(board),
        "board_public": len(board) >= 3,
        "board_institutions": len(inst),
        "board_countries": len(countries) or None,
        "reviews_per_paper_min": None if least is None else int(least),
        "review_median_days": median,
        "retraction_notices_complete": conn.execute(
            text(
                "SELECT NOT EXISTS (SELECT 1 FROM articles WHERE journal_id = :j AND retracted_at IS NOT NULL "
                "AND coalesce(btrim(retraction_notice), '') = '')"
            ),
            {"j": jid},
        ).scalar_one(),
        "declarations_captured": True,  # the database refuses a submission without every declaration
        **{k: (manual[k] if isinstance(manual.get(k), bool) else None) for k in MANUAL_FACTS},
        "citations": None,
    }


def _oai_ok(conn: Connection, settings: Settings, journal: Any, arts: list[Any]) -> bool:
    """Ask our own OAI-PMH provider for every record and look for protocol errors. Nothing leaves this process."""
    base = settings.public_base_url.rstrip("/")
    pub = publication.publication_settings(journal)

    def fetch(**kw: Any) -> list[Any]:
        return publication.load_articles(conn, settings, journal.id, **kw)

    p = Provider(
        base_url=f"{base}/api/v1/oai",
        repo_name=pub["journal_title"],
        admin_email=settings.mail_from,
        domain=urlparse(base).hostname or "localhost",
        earliest=lambda: min((a.updated_at for a in arts), default=None),
        fetch=fetch,
    )
    try:
        root = etree.fromstring(p.respond([("verb", "ListRecords"), ("metadataPrefix", "oai_dc")]).encode())
    except etree.XMLSyntaxError:
        return False
    ns = {"o": "http://www.openarchives.org/OAI/2.0/"}
    if root.findall(".//o:error", ns):
        return False
    return len(root.findall(".//o:record", ns)) >= min(len(arts), 1)


def _status(v: float | None, need: float) -> str:
    return "unknown" if v is None else "ok" if v >= need else "watch" if v >= need * 0.8 else "gap"


def _intl_value(f: dict[str, Any]) -> str:
    if f["author_countries"] is None:
        return "no author countries recorded yet" if f["author_count"] else "no articles yet"
    return (
        f"{round(f['intl_author_share'] * 100)}% of authors from outside the home country, "
        f"{f['author_countries']} countries, country known for {round(f['author_country_share'] * 100)}% of authors"
    )


def monitor(f: dict[str, Any], cfg: dict[str, Any]) -> list[dict[str, Any]]:
    """The measures from the dashboard brief, each with a status of ok, watch, gap, unknown or not_connected."""

    def pct(v: float | None, empty: str = "no articles yet") -> str:
        return empty if v is None else f"{round(v * 100)}%"

    doi = f["doi_deposit_success"] if f["doi_deposit_success"] is not None else f["doi_share"]
    reg = f["regularity_ok"]
    rev = f["review_median_days"]
    return [
        {
            "key": "regularity",
            "label": "Publication regularity and punctuality",
            "value": "issue frequency not decided" if reg is None else "on schedule" if reg else "behind schedule",
            "status": "unknown" if reg is None else "ok" if reg else "gap",
            "detail": f"Issues published in the last 12 months ({f['issues_last_12m']}) against the target of {cfg.get('issues_per_year') or 'n/a'} a year.",
        },
        {
            "key": "doi",
            "label": "DOI registration success",
            "value": pct(doi),
            "status": _status(doi, 1.0),
            "detail": f"Articles whose deposit Crossref accepted. Deposit files prepared: {f['doi_deposits_prepared']}, failed: {f['doi_deposits_failed']}. Crossref is not contacted from here.",
        },
        {
            "key": "metadata",
            "label": "Metadata completeness",
            "value": pct(f["metadata_complete_share"]),
            "status": _status(f["metadata_complete_share"], 0.95),
            "detail": "Abstract, three keywords and an affiliation for every author.",
        },
        {
            "key": "board",
            "label": "Editorial board diversity",
            "value": f"{f['board_size']} members, {f['board_institutions']} institution(s)"
            + (f", {f['board_countries']} countries" if f["board_countries"] else ", countries not recorded"),
            "status": "ok" if f["board_institutions"] >= 3 else "watch" if f["board_institutions"] == 2 else "gap",
            "detail": "Indexes look for a board that is not drawn from one institution. Record each member's country to measure geography.",
        },
        {
            "key": "intl",
            "label": "International author participation",
            "value": _intl_value(f),
            "status": "unknown" if f["author_countries"] is None else "ok" if f["author_countries"] >= 3 else "watch",
            "detail": "Authors outside the home country, among published authors with a recorded country. Benchmark used here: authors from at "
            "least three countries (a project benchmark, not an index rule). Older articles may have no country recorded.",
        },
        {
            "key": "review",
            "label": "Peer-review turnaround",
            "value": "fewer than 5 decisions" if rev is None else f"{round(rev)} days to first decision",
            "status": "unknown" if rev is None else "ok" if rev <= 90 else "watch",
            "detail": "Median from submission to first decision (benchmark: 90 days). Hidden below 5 papers.",
        },
        {
            "key": "citations",
            "label": "Citation performance",
            "value": "not connected",
            "status": "not_connected",
            "detail": "Needs a feed from OpenAlex or Crossref. This system cannot read citation counts on its own.",
        },
        {
            "key": "ethics",
            "label": "Publication ethics compliance",
            "value": "declarations on every submission",
            "status": "ok" if f["ethics_public"] is True and f["retraction_notices_complete"] else "unknown",
            "detail": "Seven declarations are required before submission; retractions must carry a notice. The ethics statement must also be published and confirmed.",
        },
        {
            "key": "links",
            "label": "Broken links and harvesting errors",
            "value": "no articles yet"
            if f["oai_ok"] is None
            else "article pages and OAI-PMH feed are sound"
            if f["oai_ok"] and (f["landing_ok_share"] or 0) >= 1
            else "problems found",
            "status": "unknown"
            if f["oai_ok"] is None
            else "ok"
            if f["oai_ok"] and (f["landing_ok_share"] or 0) >= 1
            else "gap",
            "detail": "Checks our own article pages (citation tags, PDF link) and our OAI-PMH feed. Links to other websites are not checked.",
        },
    ]


def report(
    conn: Connection, settings: Settings, policy: Policy, journal: Any, today: datetime | None = None
) -> dict[str, Any]:
    f = facts(conn, settings, policy, journal, today)
    cfg = _cfg(journal)
    tracker = cfg.get("tracker") or {}
    day = (today or datetime.now(UTC)).date().isoformat()
    out = []
    for ix in policy.raw["indexing"]:  # type: ignore[attr-defined]
        rows = [
            {"id": c["id"], "label": c["label"], "benchmark": bool(c.get("benchmark")), **evaluate(c, f)}
            for c in ix["criteria"]
        ]
        t = tracker.get(ix["id"]) or {}
        docs = [
            {"name": d, "done": bool((t.get("docs") or {}).get(str(i)))} for i, d in enumerate(ix.get("docs") or [])
        ]
        deadline = t.get("deadline") or ""
        out.append(
            {
                "id": ix["id"],
                "name": ix["name"],
                "stage": ix["stage"],
                "url": ix["url"],
                "verdict": verdict([r["status"] for r in rows]),
                "criteria": rows,
                "docs": docs,
                "status": t.get("status") or "not_configured",
                "action": t.get("action") or "",
                "owner": t.get("owner") or "",
                "deadline": deadline,
                "overdue": bool(deadline) and deadline < day and any(not d["done"] for d in docs),
                "outstanding": sum(1 for d in docs if not d["done"]),
            }
        )
    return {"generated_at": today or datetime.now(UTC), "facts": f, "monitor": monitor(f, cfg), "indexes": out}

"""Publishing: the frozen article record, DOIs and Crossref deposits, issues, and the automatic-publication policy.

The ONLY code path that creates an article is `publish_manuscript`. It runs inside one transaction with the state change to
PUBLISHED, and the database (migration 0008) independently refuses an article for anything that is not PUBLISHED, not approved
by the author, or not the newest clean galley.
"""

from __future__ import annotations

import json
import logging
import re
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Connection, text

from app import audit
from app.config import Settings
from app.errors import Problem
from app.mailer import queue_email
from app.policy import Policy
from app.pubmeta import crossref
from app.pubmeta.common import ORCID_RE, Article, Author
from app.workflow import notify_role, notify_user, transition

log = logging.getLogger("jeted.publication")
DEFAULT_PUBLISHER = "University of Kigali"
DOI_PREFIX_RE = re.compile(r"^10\.\d{4,9}$")


# ------------------------------------------------------------------ settings
def journal_row(conn: Connection, journal_id: uuid.UUID) -> Any:
    return conn.execute(text("SELECT id, code, name, settings FROM journals WHERE id = :j"), {"j": journal_id}).one()


def publication_settings(journal: Any) -> dict[str, Any]:
    cfg = (journal.settings or {}).get("publication") or {}
    return {
        "doi_prefix": cfg.get("doi_prefix"),
        "issn_online": cfg.get("issn_online"),
        "journal_title": cfg.get("journal_title") or journal.name,
        "abbrev_title": cfg.get("abbrev_title") or "",
        "publisher": cfg.get("publisher") or DEFAULT_PUBLISHER,
        "depositor_name": cfg.get("depositor_name"),
        "depositor_email": cfg.get("depositor_email"),
        "license": cfg.get("license") or "CC-BY-4.0",
    }


def automation(journal: Any, policy: Policy) -> dict[str, bool]:
    return {
        **policy.automation_defaults,
        **{k: bool(v) for k, v in ((journal.settings or {}).get("automation") or {}).items()},
    }


def issue_label(volume: int, number: int, year: int) -> str:
    return f"Vol. {volume}, No. {number} ({year})"


def article_url(settings: Settings, article_id: uuid.UUID | str) -> str:
    return settings.article_url_template.format(base=settings.public_base_url.rstrip("/"), id=article_id)


def galley_url(settings: Settings, article_id: uuid.UUID | str, kind: str) -> str:
    return f"{settings.public_base_url.rstrip('/')}/api/v1/public/articles/{article_id}/galley/{kind}"


# ------------------------------------------------------------------ reading the published record
_ARTICLE_SQL = (
    "SELECT a.id, a.doi, a.pages, a.license, a.published_at, a.updated_at, a.article_no, a.metadata, a.retracted_at, "
    "a.galley_xml_file_id, a.issue_id, i.volume, i.number, i.year, i.status AS issue_status, i.published_at AS issue_published_at, "
    "j.id AS journal_id, j.code, j.name, j.settings "
    "FROM articles a JOIN issues i ON i.id = a.issue_id JOIN journals j ON j.id = a.journal_id "
)


def to_article(row: Any, settings: Settings) -> Article:
    pub = publication_settings(row)
    md = row.metadata
    return Article(
        id=str(row.id),
        title=md["title"],
        abstract=md["abstract"],
        keywords=list(md["keywords"]),
        authors=[
            Author(x["name"], x.get("affiliation") or "", x.get("orcid"), x.get("country"), x.get("ror_id"))
            for x in md["authors"]
        ],
        journal_title=pub["journal_title"],
        journal_abbrev=pub["abbrev_title"],
        issn_online=pub["issn_online"],
        publisher=pub["publisher"],
        volume=row.volume,
        issue=row.number,
        year=row.year,
        article_no=row.article_no,
        pages=row.pages,
        doi=row.doi,
        license=row.license,
        published_at=row.published_at,
        updated_at=row.updated_at,
        url=article_url(settings, row.id),
        pdf_url=galley_url(settings, row.id, "pdf"),
        xml_url=galley_url(settings, row.id, "xml") if row.galley_xml_file_id else None,
        subject=md.get("subject"),
        funding=md.get("funding"),
        retracted=row.retracted_at is not None,
        extra={
            "received_at": md.get("received_at"),
            "revised_at": md.get("revised_at"),
            "article_type": md.get("article_type"),
            "accepted_at": md.get("accepted_at"),
        },
    )


def load_articles(
    conn: Connection,
    settings: Settings,
    journal_id: uuid.UUID,
    *,
    article_id: uuid.UUID | None = None,
    issue_id: uuid.UUID | None = None,
    q: str | None = None,
    frm: datetime | None = None,
    until: datetime | None = None,
    after: tuple[datetime, uuid.UUID] | None = None,
    order: str = "published",
    limit: int = 50,
    offset: int = 0,
) -> list[Article]:
    where, args = ["a.journal_id = :j"], {"j": journal_id, "l": limit, "o": offset}
    if article_id:
        where.append("a.id = :a")
        args["a"] = article_id
    if issue_id:
        where.append("a.issue_id = :i")
        args["i"] = issue_id
    if q:
        esc = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        where.append("(a.metadata->>'title' ILIKE :q OR a.metadata->>'abstract' ILIKE :q)")
        args["q"] = f"%{esc}%"
    if frm:
        where.append("a.updated_at >= :f")
        args["f"] = frm
    if until:
        where.append("a.updated_at <= :u")
        args["u"] = until
    if after:
        where.append("(a.updated_at, a.id) > (:at, :aid)")
        args["at"], args["aid"] = after
    ordering = "a.updated_at, a.id" if order == "feed" else "a.published_at DESC, a.id"
    rows = conn.execute(
        text(_ARTICLE_SQL + f"WHERE {' AND '.join(where)} ORDER BY {ordering} LIMIT :l OFFSET :o"), args
    ).all()
    return [to_article(r, settings) for r in rows]


# ------------------------------------------------------------------ DOI and deposit
def make_doi(prefix: str, journal_code: str, volume: int, number: int, article_no: int) -> str:
    return f"{prefix}/{journal_code.lower()}.{volume}.{number}.{article_no}"


def register_doi(conn: Connection, settings: Settings, article_id: uuid.UUID) -> str | None:
    """Give a published article its DOI and queue the Crossref deposit — only when the journal has a prefix (decision D2:
    until the University is a Crossref member the article is published with DOI 'pending')."""
    row = conn.execute(text(_ARTICLE_SQL + "WHERE a.id = :a"), {"a": article_id}).one()
    pub = publication_settings(row)
    if row.doi or not pub["doi_prefix"]:
        return str(row.doi) if row.doi else None
    doi = make_doi(pub["doi_prefix"], row.code, row.volume, row.number, row.article_no)
    conn.execute(text("UPDATE articles SET doi = :d WHERE id = :a AND doi IS NULL"), {"d": doi, "a": article_id})
    art = to_article(conn.execute(text(_ARTICLE_SQL + "WHERE a.id = :a"), {"a": article_id}).one(), settings)
    xml = crossref.build_deposit(
        art,
        depositor_name=pub["depositor_name"],
        depositor_email=pub["depositor_email"],
        registrant=pub["publisher"],
    )
    problems = crossref.check_structure(xml)
    if problems:  # never queue a deposit we know is wrong
        raise RuntimeError("generated Crossref XML failed the structural check: " + "; ".join(problems))
    conn.execute(
        text("INSERT INTO doi_deposits (article_id, deposit_xml, xml_sha256) VALUES (:a, :x, :h)"),
        {"a": article_id, "x": xml, "h": crossref.sha256(xml)},
    )
    return doi


# ------------------------------------------------------------------ the frozen record
def snapshot(conn: Connection, ms_id: uuid.UUID) -> dict[str, Any]:
    """What the public record says, taken once. Author e-mail addresses are NOT part of it."""
    m = conn.execute(
        text(
            "SELECT title, abstract, keywords, subject, article_type, jel, funding, received_at, "
            "(SELECT max(decided_at) FROM editorial_decisions WHERE manuscript_id = m.id AND type = 'accept') AS accepted_at, "
            "(SELECT max(at) FROM timeline_events WHERE manuscript_id = m.id AND to_state = 'REVISION_SUBMITTED') AS revised_at "
            "FROM manuscripts m WHERE id = :m"
        ),
        {"m": ms_id},
    ).one()
    authors = conn.execute(
        text(
            "SELECT name, affiliation, orcid, country, ror_id FROM manuscript_authors WHERE manuscript_id = :m ORDER BY position"
        ),
        {"m": ms_id},
    ).all()
    return {
        "title": m.title.strip(),
        "abstract": m.abstract.strip(),
        "keywords": list(m.keywords),
        "subject": m.subject,
        "article_type": m.article_type,
        "jel": list(m.jel),
        "funding": m.funding,
        "received_at": m.received_at.isoformat() if m.received_at else None,
        "revised_at": m.revised_at.isoformat() if m.revised_at else None,
        "accepted_at": m.accepted_at.isoformat() if m.accepted_at else None,
        "authors": [
            {
                "name": a.name.strip(),
                "affiliation": a.affiliation.strip(),
                "orcid": a.orcid if a.orcid and ORCID_RE.fullmatch(a.orcid) else None,
                "country": a.country,
                "ror_id": a.ror_id,
            }
            for a in authors
        ],
    }


# ------------------------------------------------------------------ issues
def open_issue(conn: Connection, journal_id: uuid.UUID) -> Any | None:
    """The issue now being filled: the earliest one still in preparation."""
    return conn.execute(
        text(
            "SELECT id, volume, number, year FROM issues WHERE journal_id = :j AND status = 'in_preparation' "
            "ORDER BY year, volume, number LIMIT 1"
        ),
        {"j": journal_id},
    ).first()


def blocking_integrity_case(conn: Connection, ms_id: uuid.UUID) -> bool:
    return (
        conn.execute(
            text("SELECT 1 FROM integrity_cases WHERE manuscript_id = :m AND status = 'open' LIMIT 1"), {"m": ms_id}
        ).first()
        is not None
    )


# ------------------------------------------------------------------ publishing
def publish_manuscript(
    conn: Connection,
    policy: Policy,
    settings: Settings,
    *,
    ms_id: uuid.UUID,
    issue_id: uuid.UUID,
    journal_id: uuid.UUID,
    actor_role: str,
    actor_id: uuid.UUID | None,
    note: str,
    ip: str | None = None,
) -> dict[str, Any]:
    """SCHEDULED -> PUBLISHED, and the article record, in one transaction. The caller commits."""
    ms = conn.execute(
        text(
            "SELECT id, state::text AS state, tracking_no, submitter_id, handling_editor_id FROM manuscripts "
            "WHERE id = :m AND journal_id = :j FOR UPDATE"
        ),
        {"m": ms_id, "j": journal_id},
    ).first()
    if ms is None:
        raise Problem(404, "not_found", "Manuscript not found.")
    if ms.state != "SCHEDULED":
        raise Problem(
            409, "wrong_state", f"Only a scheduled manuscript can be published (it is {ms.state}).", state=ms.state
        )
    if blocking_integrity_case(conn, ms_id):
        raise Problem(
            409, "integrity_case_open", "An open research-integrity case blocks publication until it is closed."
        )
    issue = conn.execute(
        text("SELECT id, volume, number, year, status FROM issues WHERE id = :i AND journal_id = :j FOR UPDATE"),
        {"i": issue_id, "j": journal_id},
    ).first()
    if issue is None:
        raise Problem(404, "issue_not_found", "No such issue.")
    if issue.status != "in_preparation":
        raise Problem(409, "issue_closed", "That issue is already published; choose an issue in preparation.")
    rec = conn.execute(
        text("SELECT approved_file_id FROM production_records WHERE manuscript_id = :m"), {"m": ms_id}
    ).first()
    if rec is None or rec.approved_file_id is None:
        raise Problem(409, "proofs_not_approved", "The author has not approved the proofs.")
    newest = conn.execute(
        text(
            "SELECT id FROM manuscript_files WHERE manuscript_id = :m AND kind = 'galley_pdf' ORDER BY version DESC LIMIT 1"
        ),
        {"m": ms_id},
    ).scalar_one_or_none()  # the NEWEST upload, whatever its scan state: a pending or infected newer file blocks publication
    if newest != rec.approved_file_id:
        raise Problem(409, "stale_proofs", "A newer galley exists than the one the author approved; send proofs again.")
    xml_galley = conn.execute(
        text(
            "SELECT id FROM manuscript_files WHERE manuscript_id = :m AND kind = 'galley_xml' AND scan = 'clean' "
            "ORDER BY version DESC LIMIT 1"
        ),
        {"m": ms_id},
    ).scalar_one_or_none()
    label = issue_label(issue.volume, issue.number, issue.year)
    transition(
        conn,
        policy,
        manuscript_id=ms_id,
        to_state="PUBLISHED",
        actor_role=actor_role,
        actor_id=actor_id,
        journal_id=journal_id,
        note=f"{note} — {label}",
        ip=ip,
    )
    article_no = conn.execute(
        text("SELECT COALESCE(max(article_no), 0) + 1 FROM articles WHERE issue_id = :i"), {"i": issue_id}
    ).scalar_one()
    article_id = conn.execute(
        text(
            "INSERT INTO articles (manuscript_id, issue_id, journal_id, article_no, metadata, galley_pdf_file_id, galley_xml_file_id, license) "
            "VALUES (:m, :i, :j, :n, CAST(:md AS jsonb), :g, :x, :lic) RETURNING id"
        ),
        {
            "m": ms_id,
            "i": issue_id,
            "j": journal_id,
            "n": article_no,
            "md": json.dumps(snapshot(conn, ms_id)),
            "g": rec.approved_file_id,
            "x": xml_galley,
            "lic": publication_settings(journal_row(conn, journal_id))["license"],
        },
    ).scalar_one()
    doi = register_doi(conn, settings, article_id)
    audit.record(
        conn,
        action="article.publish",
        entity=f"article:{article_id}",
        actor_id=actor_id,
        actor_role=actor_role,
        journal_id=journal_id,
        detail={
            "manuscript": str(ms_id),
            "issue": label,
            "article_no": article_no,
            "doi": doi,
            "automatic": actor_role == "system",
        },
        ip=ip,
    )
    url = article_url(settings, article_id)
    author = conn.execute(
        text("SELECT id, email::text AS email FROM users WHERE id = :u"), {"u": ms.submitter_id}
    ).one()
    notify_user(conn, author.id, f"Your article {ms.tracking_no} is published.", url)
    queue_email(
        conn,
        to_address=author.email,
        to_user_id=author.id,
        template="published",
        subject=f"Your article is published — {ms.tracking_no}",
        body=f"Your article is now online in {label}.\n\n{url}\n"
        + (f"DOI: https://doi.org/{doi}\n" if doi else "A DOI will be added when it is registered.\n"),
    )
    notify_role(conn, journal_id, "eic", f"{ms.tracking_no} was published in {label}.", url)
    return {"article_id": str(article_id), "doi": doi, "issue": label, "article_no": article_no, "url": url}


def publish_ready(
    conn: Connection, policy: Policy, settings: Settings, journal_id: uuid.UUID, only: uuid.UUID | None = None
) -> list[str]:
    """The automatic-publication policy. For each manuscript whose author has approved the proofs, and only if the journal's
    `autoPublish` is on and an issue is open, the SYSTEM schedules and publishes it. It never touches a manuscript with an open
    integrity case, without an approved current galley, or when no issue is in preparation. Returns the article ids published.

    Each manuscript is handled in its own savepoint: one that cannot be published does not stop the others."""
    journal = journal_row(conn, journal_id)
    if not automation(journal, policy).get("autoPublish"):
        return []
    issue = open_issue(conn, journal_id)
    if issue is None:
        return []
    ready = [
        r.manuscript_id
        for r in conn.execute(
            text(
                "SELECT p.manuscript_id FROM production_records p JOIN manuscripts m ON m.id = p.manuscript_id "
                "WHERE m.journal_id = :j AND m.state = 'PROOFING' AND p.approved_at IS NOT NULL "
                "AND (CAST(:only AS uuid) IS NULL OR m.id = CAST(:only AS uuid)) ORDER BY p.approved_at, p.manuscript_id"
            ),
            {"j": journal_id, "only": only},
        )
    ]
    done: list[str] = []
    for ms_id in ready:
        sp = conn.begin_nested()
        try:
            transition(
                conn,
                policy,
                manuscript_id=ms_id,
                to_state="SCHEDULED",
                actor_role="system",
                actor_id=None,
                journal_id=journal_id,
                note=f"Automatic: proofs approved; scheduled into {issue_label(issue.volume, issue.number, issue.year)}",
            )
            res = publish_manuscript(
                conn,
                policy,
                settings,
                ms_id=ms_id,
                issue_id=issue.id,
                journal_id=journal_id,
                actor_role="system",
                actor_id=None,
                note="Automatic: published under the editor-in-chief's automation policy",
            )
            sp.commit()
            done.append(res["article_id"])
        except Problem as exc:
            sp.rollback()
            log.info("automatic publication of %s skipped: %s", ms_id, exc.code)
    return done

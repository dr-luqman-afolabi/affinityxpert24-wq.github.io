"""B6 public side: the published record for readers and machines. No session, no cookies; only what was frozen at publication.

Nothing here can reach a manuscript, a review, a person's e-mail address or a file that is not the published galley:
every query starts from the `articles` table (a snapshot), never from `manuscripts`.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Annotated, Any, Literal
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import HTMLResponse, StreamingResponse
from sqlalchemy import Connection, text

from app import publication, ror
from app.config import Settings
from app.deps import Journal, get_conn, get_journal, get_settings_dep
from app.errors import Problem
from app.policy import get_policy
from app.pubmeta import citation, landing
from app.pubmeta.common import Article
from app.pubmeta.oai import Provider

router = APIRouter(tags=["public"])
Conn = Annotated[Connection, Depends(get_conn)]
CACHE = "public, max-age=300"


def _article(conn: Connection, settings: Settings, journal: Journal, article_id: uuid.UUID) -> Article:
    found = publication.load_articles(conn, settings, journal.id, article_id=article_id, limit=1)
    if not found:
        raise Problem(404, "not_found", "No such article.")
    return found[0]


def _type_card(key: str | None) -> dict[str, Any] | None:
    """The article type as the reader sees it: its name, and whether it is research content. None for articles from before types existed."""
    found = next((t for t in get_policy().raw["article_types"] if t["key"] == key), None)  # type: ignore[attr-defined]
    return {"key": found["key"], "name": found["name"], "research": bool(found["research"])} if found else None


def _card(a: Article) -> dict[str, Any]:
    return {
        "id": a.id,
        "title": a.title,
        "abstract": a.abstract,
        "keywords": a.keywords,
        "authors": [
            {
                "name": x.name,
                "affiliation": x.affiliation,
                "orcid": x.orcid,
                "country": x.country,
                "ror": ror.url(x.ror_id) if x.ror_id else None,
            }
            for x in a.authors
        ],
        "issue": {
            "volume": a.volume,
            "number": a.issue,
            "year": a.year,
            "label": publication.issue_label(a.volume, a.issue, a.year),
        },
        "article_no": a.article_no,
        "pages": a.pages,
        "doi": a.doi,
        "doi_url": a.doi_url,
        "license": a.license,
        "article_type": _type_card(a.extra.get("article_type")),
        "received_at": a.extra.get("received_at"),
        "revised_at": a.extra.get("revised_at"),
        "accepted_at": a.extra.get("accepted_at"),
        "published_at": a.published_at,
        "subject": a.subject,
        "retracted": a.retracted,
        "links": {"html": a.url, "pdf": a.pdf_url, "xml": a.xml_url},
    }


@router.get("/public/articles")
def list_articles(
    response: Response,
    conn: Conn,
    journal: Journal = Depends(get_journal),
    settings: Settings = Depends(get_settings_dep),
    issue: uuid.UUID | None = None,
    q: Annotated[str | None, Query(min_length=2, max_length=100)] = None,
    page: Annotated[int, Query(ge=1, le=10000)] = 1,
    per_page: Annotated[int, Query(ge=1, le=50)] = 20,
) -> dict[str, Any]:
    rows = publication.load_articles(
        conn, settings, journal.id, issue_id=issue, q=q, limit=per_page + 1, offset=(page - 1) * per_page
    )
    response.headers["Cache-Control"] = CACHE
    return {
        "items": [_card(a) for a in rows[:per_page]],
        "page": page,
        "per_page": per_page,
        "has_more": len(rows) > per_page,
    }


@router.get("/public/articles/{article_id}")
def get_article(
    article_id: uuid.UUID,
    response: Response,
    conn: Conn,
    journal: Journal = Depends(get_journal),
    settings: Settings = Depends(get_settings_dep),
) -> dict[str, Any]:
    a = _article(conn, settings, journal, article_id)
    response.headers["Cache-Control"] = CACHE
    return {
        **_card(a),
        "received_at": a.extra.get("received_at"),
        "accepted_at": a.extra.get("accepted_at"),
        "funding": a.funding,
        "cite": {
            "bibtex": f"{a.url.rsplit('/html', 1)[0]}/cite/bibtex",
            "ris": f"{a.url.rsplit('/html', 1)[0]}/cite/ris",
        },
    }


@router.get("/public/articles/{article_id}/html", response_class=HTMLResponse)
def article_page(
    article_id: uuid.UUID,
    conn: Conn,
    journal: Journal = Depends(get_journal),
    settings: Settings = Depends(get_settings_dep),
) -> HTMLResponse:
    a = _article(conn, settings, journal, article_id)
    return HTMLResponse(landing.page(a), headers={"Cache-Control": CACHE, "Content-Security-Policy": landing.CSP})


@router.get("/public/articles/{article_id}/cite/{fmt}")
def cite(
    article_id: uuid.UUID,
    fmt: Literal["bibtex", "ris", "apa", "harvard"],
    conn: Conn,
    journal: Journal = Depends(get_journal),
    settings: Settings = Depends(get_settings_dep),
) -> Response:
    a = _article(conn, settings, journal, article_id)
    formats: dict[str, tuple[str, str, str]] = {
        "bibtex": (citation.bibtex(a), "application/x-bibtex", "bib"),
        "ris": (citation.ris(a), "application/x-research-info-systems", "ris"),
        "apa": (citation.apa(a), "text/plain", "apa.txt"),
        "harvard": (citation.harvard(a), "text/plain", "harvard.txt"),
    }
    body, media, ext = formats[fmt]
    return Response(
        body,
        media_type=f"{media}; charset=utf-8",
        headers={"Cache-Control": CACHE, "Content-Disposition": f'attachment; filename="{citation.cite_key(a)}.{ext}"'},
    )


@router.get("/public/articles/{article_id}/galley/{kind}")
def galley(
    article_id: uuid.UUID,
    kind: Literal["pdf", "xml"],
    request: Request,
    conn: Conn,
    journal: Journal = Depends(get_journal),
) -> StreamingResponse:
    """Only the file frozen into the article record is served — never 'the newest file of the manuscript'."""
    col = "galley_pdf_file_id" if kind == "pdf" else "galley_xml_file_id"
    f = conn.execute(
        text(
            f"SELECT f.storage_key, f.size_bytes, f.original_name FROM articles a JOIN manuscript_files f ON f.id = a.{col} "
            "WHERE a.id = :a AND a.journal_id = :j AND f.scan = 'clean'"
        ),
        {"a": article_id, "j": journal.id},
    ).first()
    if f is None:
        raise Problem(404, "not_found", "No such file.")
    stream = request.app.state.storage.open(f.storage_key)

    def body() -> Iterator[bytes]:
        try:
            while chunk := stream.read(1 << 16):
                yield chunk
        finally:
            stream.close()

    name = f"{article_id}.{kind}"
    return StreamingResponse(
        body(),
        media_type="application/pdf" if kind == "pdf" else "application/xml",
        headers={
            "Content-Length": str(f.size_bytes),
            "Cache-Control": CACHE,
            "Content-Disposition": f'inline; filename="{name}"',
        },
    )


@router.get("/public/issues")
def list_issues(response: Response, conn: Conn, journal: Journal = Depends(get_journal)) -> dict[str, Any]:
    rows = conn.execute(
        text(
            "SELECT i.id, i.volume, i.number, i.year, i.status, i.published_at, "
            "(SELECT count(*) FROM articles a WHERE a.issue_id = i.id) AS articles FROM issues i "
            "WHERE i.journal_id = :j AND EXISTS (SELECT 1 FROM articles a WHERE a.issue_id = i.id) "
            "ORDER BY i.year DESC, i.volume DESC, i.number DESC"
        ),
        {"j": journal.id},
    ).all()
    response.headers["Cache-Control"] = CACHE
    return {
        "items": [
            {
                "id": str(r.id),
                "volume": r.volume,
                "number": r.number,
                "year": r.year,
                "status": r.status,
                "label": publication.issue_label(r.volume, r.number, r.year),
                "published_at": r.published_at,
                "articles": r.articles,
            }
            for r in rows
        ]
    }


@router.get("/oai")
def oai(
    request: Request,
    conn: Conn,
    journal: Journal = Depends(get_journal),
    settings: Settings = Depends(get_settings_dep),
) -> Response:
    """OAI-PMH 2.0 (GET). Protocol errors are HTTP 200 with an <error> element, as the specification requires."""
    j = publication.journal_row(conn, journal.id)
    pub = publication.publication_settings(j)
    base = settings.public_base_url.rstrip("/")

    def fetch(**kw: Any) -> list[Article]:
        return publication.load_articles(conn, settings, journal.id, **kw)

    def earliest() -> Any:
        return conn.execute(
            text("SELECT min(updated_at) FROM articles WHERE journal_id = :j"), {"j": journal.id}
        ).scalar_one()

    provider = Provider(
        base_url=f"{base}/api/v1/oai",
        repo_name=pub["journal_title"],
        admin_email=settings.mail_from,
        domain=urlparse(base).hostname or "localhost",
        earliest=earliest,
        fetch=fetch,
    )
    xml = provider.respond(list(request.query_params.multi_items()))
    return Response(xml, media_type="text/xml; charset=utf-8", headers={"Cache-Control": "public, max-age=60"})

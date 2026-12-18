"""Helpers for the B6 production/publication tests: drive a manuscript to production, upload galleys, publish."""

from __future__ import annotations

import json
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

from tests.docfiles import make_pdf
from tests.reviewhelpers import LETTER, assigned
from tests.subhelpers import Actor, advance, state_of

JATS = b'<?xml version="1.0" encoding="UTF-8"?><article xmlns:xlink="http://www.w3.org/1999/xlink"><front><article-meta/></front></article>'
GOOD_PUB = {
    "doi_prefix": "10.99999",
    "issn_online": "2049-3630",
    "depositor_name": "University of Kigali",
    "depositor_email": "JETED@uok.ac.rw",
}


def reset_publication(
    admin: psycopg.Connection, *, auto_publish: bool = True, publication: dict[str, Any] | None = None
) -> None:
    """Clean slate for the published record and the journal's settings (superuser; triggers off just for the cleanup)."""
    admin.execute("SET session_replication_role = replica")
    admin.execute("DELETE FROM doi_deposits")
    admin.execute("DELETE FROM articles")
    admin.execute("DELETE FROM issues")
    admin.execute(
        "UPDATE production_records SET approved_at = NULL, approved_by = NULL, approved_file_id = NULL"
    )  # nobody left waiting from an earlier test
    admin.execute("SET session_replication_role = DEFAULT")
    settings: dict[str, Any] = {"automation": {"autoPublish": auto_publish}}
    if publication:
        settings["publication"] = publication
    admin.execute("UPDATE journals SET settings = %s WHERE code = 'JETED'", (Jsonb(settings),))


def new_issue(eic: Actor, volume: int = 1, number: int = 1, year: int = 2027) -> str:
    r = eic.post("/issues", json={"volume": volume, "number": number, "year": year})
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


def to_production(
    app: object, admin: psycopg.Connection, author: Actor, eic: Actor, *, title: str | None = None
) -> tuple[str, Actor]:
    """Through the real workflow to an ACCEPTED decision (production starts automatically): (manuscript, handling editor)."""
    ms, editor = assigned(app, admin, author, eic)
    advance(app, admin, ms, "REVIEWERS_INVITED", "editor", editor.id)
    advance(app, admin, ms, "IN_REVIEW", "system")
    advance(app, admin, ms, "DECISION_PENDING", "system")
    if title is not None:
        admin.execute("UPDATE manuscripts SET title = %s WHERE id = %s", (title, ms))
    r = editor.post(f"/manuscripts/{ms}/decision", json={"type": "accept", "letter": LETTER})
    assert r.status_code == 200, r.text
    assert state_of(admin, ms) == "IN_PRODUCTION"
    return ms, editor


def galley(
    staff: Actor, ms: str, data: bytes | None = None, *, kind: str = "galley_pdf", name: str = "typeset.pdf"
) -> Any:
    return staff.c.post(
        f"/api/v1/manuscripts/{ms}/galleys",
        params={"kind": kind, "filename": name},
        content=data if data is not None else make_pdf(),
        headers={**staff.h, "content-type": "application/octet-stream"},
    )


def send_proofs(staff: Actor, ms: str) -> str:
    """Upload a galley, send proofs; returns the galley file id."""
    r = galley(staff, ms)
    assert r.status_code == 201, r.text
    fid = str(r.json()["id"])
    r = staff.post(f"/manuscripts/{ms}/production/proof")
    assert r.status_code == 200, r.text
    return fid


def approve(author: Actor, ms: str, fid: str) -> Any:
    return author.post(f"/manuscripts/{ms}/proofs/approve", json={"galley_file_id": fid})


def published_article(app: object, admin: psycopg.Connection, author: Actor, eic: Actor, **kw: Any) -> tuple[str, str]:
    """A manuscript carried all the way to PUBLISHED by the automatic policy. Returns (manuscript id, article id)."""
    ms, editor = to_production(app, admin, author, eic, **kw)
    fid = send_proofs(editor, ms)
    r = approve(author, ms, fid)
    assert r.status_code == 200 and r.json()["state"] == "PUBLISHED", r.text
    art = admin.execute("SELECT id FROM articles WHERE manuscript_id = %s", (ms,)).fetchone()[0]
    return ms, str(art)


def jdump(x: Any) -> str:
    return json.dumps(x, default=str)

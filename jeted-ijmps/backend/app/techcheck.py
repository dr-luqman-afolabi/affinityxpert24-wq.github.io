"""Automated technical checks (mirrors the prototype's autoTechCheck). They HOLD a submission for a human; they never reject.

Honest limits: similarity screening is NOT implemented in the backend yet and is reported as `pass: null` (not run), never as
passed. The scope check is an advisory keyword hint (also `pass: null`): it never holds a submission.
"""

from __future__ import annotations

import json
import tempfile
import uuid
from pathlib import Path
from typing import Any

from sqlalchemy import Connection, text

from app.ai import ai_settings, scope_hint
from app.anonymise import body_text_hits, find_identity_leaks
from app.policy import Policy
from app.storage import Storage


def identity_tokens(authors: list[dict[str, Any]], submitter_email: str) -> list[str]:
    toks: set[str] = {submitter_email.lower(), submitter_email.split("@")[0].lower()}
    for a in authors:
        toks.update(w for w in str(a["name"]).replace(",", " ").split() if len(w) > 3)
        for k in ("email", "orcid"):
            if a.get(k):
                toks.add(str(a[k]).lower())
        if a.get("affiliation") and len(str(a["affiliation"])) > 6:
            toks.add(str(a["affiliation"]).lower())
    return sorted(t for t in toks if len(t) >= 4)


def latest_declarations(conn: Connection, manuscript_id: uuid.UUID) -> dict[str, bool]:
    rows = conn.execute(
        text("SELECT DISTINCT ON (key) key, accepted FROM declarations WHERE manuscript_id = :m ORDER BY key, at DESC"),
        {"m": manuscript_id},
    )
    return {r.key: r.accepted for r in rows}


def run(conn: Connection, policy: Policy, storage: Storage, manuscript_id: uuid.UUID) -> dict[str, Any]:
    ms = conn.execute(
        text(
            "SELECT m.id, u.email::text AS submitter_email FROM manuscripts m JOIN users u ON u.id = m.submitter_id WHERE m.id = :m"
        ),
        {"m": manuscript_id},
    ).one()
    authors = [
        dict(r)
        for r in conn.execute(
            text("SELECT name, affiliation, email, orcid FROM manuscript_authors WHERE manuscript_id = :m"),
            {"m": manuscript_id},
        ).mappings()
    ]
    files = conn.execute(
        text(
            "SELECT id, kind::text AS kind, version, scan::text AS scan, reviewer_visible, storage_key, original_name FROM manuscript_files "
            "WHERE manuscript_id = :m ORDER BY kind, version"
        ),
        {"m": manuscript_id},
    ).all()
    checks: list[dict[str, Any]] = []
    hold: list[str] = []

    def add(label: str, passed: bool | None, detail: str = "") -> None:
        checks.append({"label": label, "pass": passed, "detail": detail})
        if passed is False:
            hold.append(label + (f": {detail}" if detail else ""))

    latest = {
        k: max((f for f in files if f.kind == k), key=lambda f: f.version, default=None)
        for k in ("manuscript", "reviewer_copy")
    }
    add(
        "Required files present",
        latest["manuscript"] is not None and latest["reviewer_copy"] is not None,
        "" if latest["reviewer_copy"] else "no anonymised reviewer copy could be produced",
    )
    bad = [f"{f.kind} v{f.version} is {f.scan}" for f in files if f.scan != "clean"]
    add("Virus scan (all files)", not bad, "; ".join(bad))
    decl = latest_declarations(conn, manuscript_id)
    missing = [k for k in policy.declarations if not decl.get(k)]
    add("Declarations complete", not missing, ", ".join(missing))

    tokens = identity_tokens(authors, ms.submitter_email)
    rc = latest["reviewer_copy"]
    if rc is None:
        add("Anonymisation (metadata and basic text check)", False, "no reviewer copy to inspect")
    else:
        ext = rc.original_name.rsplit(".", 1)[-1]
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / f"copy.{ext}"
            with storage.open(rc.storage_key) as src, p.open("wb") as dst:
                while chunk := src.read(65536):
                    dst.write(chunk)
            leaks = find_identity_leaks(p, ext, tokens)
            hits = body_text_hits(p, ext, tokens)
        detail = ""
        if leaks:
            detail = "metadata still identifies an author: " + "; ".join(leaks[:3])
        elif hits:
            detail = "possible author identity in the body text: " + ", ".join(hits[:4])
        add("Anonymisation (metadata and basic text check)", not (leaks or hits), detail)
    ms_row = conn.execute(
        text(
            "SELECT m.title, m.abstract, m.keywords, m.subject, j.settings FROM manuscripts m JOIN journals j ON j.id = m.journal_id WHERE m.id = :m"
        ),
        {"m": manuscript_id},
    ).one()
    hint = scope_hint(
        ms_row.title or "",
        ms_row.abstract or "",
        ms_row.keywords or [],
        ms_row.subject,
        ai_settings(ms_row.settings)["scopeTerms"],
    )
    add(  # advisory: never holds a submission (pass stays null); the editor judges scope
        "Within journal scope (keyword check, advisory)",
        None,
        ("Advisory: few scope terms matched" if hint["flag"] else "Advisory: matched " + ", ".join(hint["hits"][:6]))
        + " — the editor judges scope",
    )
    add(
        "Similarity screening",
        None,
        "NOT RUN — no similarity service connected (decision D1); the editor records the result manually",
    )
    result = {"checks": checks, "hold": hold}
    conn.execute(
        text("UPDATE manuscripts SET tech_check = CAST(:t AS jsonb) WHERE id = :m"),
        {"t": json.dumps(result), "m": manuscript_id},
    )
    return result

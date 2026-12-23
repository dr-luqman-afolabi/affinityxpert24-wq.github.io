"""Upload pipeline, in two phases so a slow scan never holds a database lock:

  phase 1 `register_upload`: short transaction — allocate the version number, store the object, insert the row as scan='pending'.
  phase 2 `finalise_file`:   scan; clean -> usable (+ anonymised reviewer copy for manuscripts); infected -> payload deleted and the
                             author told; scanner error -> stays pending (FAIL CLOSED, retried by `rescan_pending`).

A file that is not scan='clean' can never be downloaded, counted as submitted, or shown to a reviewer (also enforced by a CHECK
constraint for reviewer visibility).
"""

from __future__ import annotations

import hashlib
import json
import tempfile
import uuid
from pathlib import Path
from typing import Any

from sqlalchemy import Connection, text

from app import audit
from app.anonymise import make_reviewer_copy
from app.files import FileInfo
from app.mailer import queue_email
from app.scan import Scanner
from app.storage import Storage
from app.workflow import notify_user


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def register_upload(
    conn: Connection,
    storage: Storage,
    *,
    manuscript_id: uuid.UUID,
    round_: int,
    journal_id: uuid.UUID,
    user_id: uuid.UUID,
    kind: str,
    display_name: str,
    tmp_path: Path,
    sha256: str,
    size: int,
    info: FileInfo,
    ip: str | None,
    actor_role: str = "author",
) -> dict[str, Any]:
    conn.execute(
        text("SELECT 1 FROM manuscripts WHERE id = :m FOR UPDATE"), {"m": manuscript_id}
    ).one()  # serialises version allocation
    version = conn.execute(
        text(
            "SELECT COALESCE(MAX(version), 0) + 1 FROM manuscript_files WHERE manuscript_id = :m AND kind = CAST(:k AS file_kind)"
        ),
        {"m": manuscript_id, "k": kind},
    ).scalar_one()
    file_id = uuid.uuid4()
    key = f"m/{manuscript_id}/{file_id}"
    storage.put(key, tmp_path)  # if this raises, the transaction rolls back and no row exists
    conn.execute(
        text(
            "INSERT INTO manuscript_files (id, manuscript_id, kind, round, version, original_name, size_bytes, sha256, storage_key, uploaded_by, meta) "
            "VALUES (:id, :m, CAST(:k AS file_kind), :r, :v, :n, :s, :h, :key, :u, CAST(:meta AS jsonb))"
        ),
        {
            "id": file_id,
            "m": manuscript_id,
            "k": kind,
            "r": round_,
            "v": version,
            "n": display_name,
            "s": size,
            "h": sha256,
            "key": key,
            "u": user_id,
            "meta": json.dumps({"ext": info.ext, "pages": info.pages}),
        },
    )
    audit.record(
        conn,
        action="file.upload",
        entity=f"manuscript:{manuscript_id}",
        actor_id=user_id,
        actor_role=actor_role,
        journal_id=journal_id,
        detail={"file_id": str(file_id), "kind": kind, "version": version, "sha256": sha256, "size": size},
        ip=ip,
    )
    return {"id": file_id, "kind": kind, "version": version}


def _fetch(storage: Storage, key: str, dst: Path) -> None:
    with storage.open(key) as src, dst.open("wb") as out:
        while chunk := src.read(1 << 20):
            out.write(chunk)


def finalise_file(
    conn: Connection, storage: Storage, scanner: Scanner, *, file_id: uuid.UUID, journal_id: uuid.UUID
) -> str:
    """Scan one pending file. Returns the resulting status (clean | infected | pending)."""
    row = (
        conn.execute(
            text(
                "SELECT f.*, f.kind::text AS kind_s, f.scan::text AS scan_s, m.submitter_id, m.tracking_no FROM manuscript_files f "
                "JOIN manuscripts m ON m.id = f.manuscript_id WHERE f.id = :i FOR UPDATE OF f"
            ),
            {"i": file_id},
        )
        .mappings()
        .first()
    )
    if row is None or row["scan_s"] != "pending":
        return str(row["scan_s"]) if row else "missing"
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "f"
        _fetch(storage, row["storage_key"], p)
        result = scanner.scan(p)
        if result.status == "error":
            conn.execute(
                text("UPDATE manuscript_files SET scan_engine = :e, scan_detail = :d WHERE id = :i"),
                {"e": result.engine, "d": result.detail, "i": file_id},
            )
            audit.record(
                conn,
                action="file.scan.error",
                entity=f"file:{file_id}",
                actor_id=None,
                actor_role="system",
                journal_id=journal_id,
                detail={"detail": result.detail},
            )
            return "pending"
        if result.status == "infected":
            conn.execute(
                text(
                    "UPDATE manuscript_files SET scan = 'infected', scanned_at = now(), scan_engine = :e, scan_detail = :d, reviewer_visible = false WHERE id = :i"
                ),
                {"e": result.engine, "d": result.detail, "i": file_id},
            )
            storage.delete(row["storage_key"])  # the payload is destroyed; the row (name, sha256) stays as evidence
            audit.record(
                conn,
                action="file.infected",
                entity=f"file:{file_id}",
                actor_id=None,
                actor_role="system",
                journal_id=journal_id,
                detail={"signature": result.detail, "kind": row["kind_s"], "sha256": row["sha256"]},
            )
            owner = (
                row["uploaded_by"] if row["kind_s"].startswith("galley_") else row["submitter_id"]
            )  # whoever uploaded it
            notify_user(
                conn,
                owner,
                f"A file you uploaded was rejected by the virus scanner ({result.detail}) and was deleted. Please check your computer and upload a clean copy.",
            )
            email = conn.execute(text("SELECT email::text FROM users WHERE id = :u"), {"u": owner}).scalar_one()
            queue_email(
                conn,
                to_address=email,
                to_user_id=owner,
                template="file_infected",
                subject="A file you uploaded was rejected",
                body="Our virus scanner flagged one of your uploaded files and it was deleted. Please scan your computer and upload a clean copy.",
            )
            return "infected"
        conn.execute(
            text(
                "UPDATE manuscript_files SET scan = 'clean', scanned_at = now(), scan_engine = :e, scan_detail = :d, "
                "reviewer_visible = (kind::text = 'reviewer_copy') WHERE id = :i"
            ),
            {"e": result.engine, "d": result.detail, "i": file_id},
        )
        audit.record(
            conn,
            action="file.scan.clean",
            entity=f"file:{file_id}",
            actor_id=None,
            actor_role="system",
            journal_id=journal_id,
            detail={"engine": result.engine},
        )
        if row["kind_s"] == "manuscript":
            _make_reviewer_copy(conn, storage, scanner, row, p, journal_id)
    return "clean"


def _make_reviewer_copy(
    conn: Connection, storage: Storage, scanner: Scanner, row: Any, original: Path, journal_id: uuid.UUID
) -> None:
    ext = (row["meta"] or {}).get("ext", "")
    if ext not in {"docx", "pdf"}:
        return
    with tempfile.TemporaryDirectory() as d:
        dst = Path(d) / f"copy.{ext}"
        try:
            removed = make_reviewer_copy(original, ext, dst)
        except Exception as exc:  # noqa: BLE001 - any failure means NO reviewer copy exists (the technical check then holds the submission)
            conn.execute(
                text("UPDATE manuscript_files SET meta = meta || CAST(:m AS jsonb) WHERE id = :i"),
                {"m": json.dumps({"anonymise_error": exc.__class__.__name__}), "i": row["id"]},
            )
            audit.record(
                conn,
                action="file.anonymise.failed",
                entity=f"file:{row['id']}",
                actor_id=None,
                actor_role="system",
                journal_id=journal_id,
                detail={"error": exc.__class__.__name__},
            )
            return
        verdict = scanner.scan(dst)  # the derived file is scanned too; it is reviewer-visible only if clean
        copy_id = uuid.uuid4()
        key = f"m/{row['manuscript_id']}/{copy_id}"
        storage.put(key, dst)
        clean = verdict.status == "clean"
        conn.execute(
            text(
                "INSERT INTO manuscript_files (id, manuscript_id, kind, round, version, original_name, size_bytes, sha256, storage_key, scan, "
                "reviewer_visible, uploaded_by, derived_from, meta, scanned_at, scan_engine, scan_detail) "
                "VALUES (:id, :m, 'reviewer_copy', :r, :v, :n, :s, :h, :key, CAST(:scan AS scan_status), :vis, :u, :d, CAST(:meta AS jsonb), "
                "CASE WHEN :clean THEN now() END, :e, :det)"
            ),
            {
                "id": copy_id,
                "m": row["manuscript_id"],
                "r": row["round"],
                "v": row["version"],
                "n": f"anonymised-manuscript-v{row['version']}.{ext}",
                "s": dst.stat().st_size,
                "h": sha256_of(dst),
                "key": key,
                "scan": "clean" if clean else "pending",
                "vis": clean,
                "u": row["uploaded_by"],
                "d": row["id"],
                "meta": json.dumps(
                    {"ext": ext, "removed": removed, "not_scrubbed": ["image EXIF", "embedded objects", "body text"]}
                ),
                "clean": clean,
                "e": verdict.engine,
                "det": verdict.detail,
            },
        )
        audit.record(
            conn,
            action="file.reviewer_copy",
            entity=f"file:{copy_id}",
            actor_id=None,
            actor_role="system",
            journal_id=journal_id,
            detail={"from": str(row["id"]), "removed": removed, "visible": clean},
        )


def rescan_pending(
    conn: Connection, storage: Storage, scanner: Scanner, journal_id: uuid.UUID, limit: int = 50
) -> dict[str, int]:
    """Retry files left 'pending' (scanner was down). To be run by the B5 worker; callable by hand today."""
    conn.execute(
        text("SELECT set_config('app.journal_id', :j, false)"), {"j": str(journal_id)}
    )  # row-level security scope
    ids = [
        r[0]
        for r in conn.execute(
            text(
                "SELECT f.id FROM manuscript_files f JOIN manuscripts m ON m.id = f.manuscript_id "
                "WHERE f.scan = 'pending' AND m.journal_id = :j ORDER BY f.uploaded_at LIMIT :l"
            ),
            {"j": journal_id, "l": limit},
        )
    ]
    out = {"clean": 0, "infected": 0, "pending": 0, "missing": 0}
    for fid in ids:
        out[finalise_file(conn, storage, scanner, file_id=fid, journal_id=journal_id)] += 1
        conn.commit()
    return out

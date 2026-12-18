"""Operations CLI. `python -m app.cli create-journal --code JETED --name "Journal of ..."`, then
`python -m app.cli create-admin --email you@uok.ac.rw --name "Name" --affiliation "University of Kigali"`.

The password is read from the JETED_NEW_PASSWORD environment variable or an interactive prompt — never from argv
(argv is visible to other users via `ps`). The admin must enrol MFA at first sign-in.
"""

from __future__ import annotations

import argparse
import getpass
import os
import sys

from sqlalchemy import text

from app import audit
from app.config import Settings, get_settings
from app.db import make_engine
from app.security import hash_password, password_problems


def create_user(
    settings: Settings, *, email: str, name: str, affiliation: str, password: str, role: str = "admin"
) -> str:
    if problems := password_problems(password, email, name):
        raise SystemExit("Password rejected: " + " ".join(problems))
    with make_engine(settings).begin() as conn:
        jid = conn.execute(
            text("SELECT id FROM journals WHERE code = :c"), {"c": settings.default_journal}
        ).scalar_one_or_none()
        if jid is None:
            raise SystemExit(f"Journal {settings.default_journal} does not exist yet; create it first.")
        uid = conn.execute(
            text(
                "INSERT INTO users (email, name, affiliation, password_hash, email_verified_at, password_changed_at) VALUES (:e,:n,:a,:p, now(), now()) RETURNING id"
            ),
            {"e": email.lower(), "n": name, "a": affiliation, "p": hash_password(password)},
        ).scalar_one()
        conn.execute(
            text("INSERT INTO journal_roles (user_id, journal_id, role) VALUES (:u,:j,CAST(:r AS journal_role))"),
            {"u": uid, "j": jid, "r": role},
        )
        audit.record(
            conn,
            action="user.create.cli",
            entity=f"user:{uid}",
            actor_id=None,
            actor_role="system",
            journal_id=jid,
            detail={"role": role},
        )
    return str(uid)


def create_journal(settings: Settings, *, code: str, name: str) -> str:
    with make_engine(settings).begin() as conn:
        jid = conn.execute(
            text("INSERT INTO journals (code, name) VALUES (:c, :n) ON CONFLICT (code) DO NOTHING RETURNING id"),
            {"c": code.upper(), "n": name},
        ).scalar_one_or_none()
        if jid is None:
            raise SystemExit(f"Journal {code.upper()} already exists.")
        audit.record(
            conn,
            action="journal.create.cli",
            entity=f"journal:{jid}",
            actor_id=None,
            actor_role="system",
            journal_id=jid,
        )
    return str(jid)


def run_worker(once: bool, only: str | None) -> int:
    import logging

    from app.mailtransport import make_transport
    from app.policy import get_policy
    from app.scan import make_scanner
    from app.storage import make_storage
    from app.worker import Worker

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    settings = get_settings()
    worker = Worker(
        make_engine(settings),
        settings,
        get_policy(),
        make_transport(settings),
        make_storage(settings),
        make_scanner(settings),
    )
    if once:
        print(worker.tick(only=set(only.split(",")) if only else None, force=True))
        return 0
    worker.run_forever()
    return 0


def run_bounce_command(args: argparse.Namespace) -> int:
    from app.worker import clear_bounce, record_bounce

    with make_engine(get_settings()).begin() as conn:
        if args.cmd == "clear-bounce":
            ok = clear_bounce(conn, args.email)
            print("suppression lifted" if ok else "no suppressed address by that name")
        else:
            if args.id is None and not args.provider_message_id:
                raise SystemExit("give --id or --provider-message-id")
            ok = record_bounce(conn, outbox_id=args.id, provider_message_id=args.provider_message_id)
            print("recorded" if ok else "nothing to record (unknown message or already bounced)")
    return 0 if ok else 1


def run_validate_crossref(xsd: str, deposit_id: str | None) -> int:
    """Validate the stored Crossref deposits against the OFFICIAL schema file (pass the file the University/Crossref supplies;
    the schemas it imports must sit next to it). Exit 0 only if every deposit validates."""
    from pathlib import Path

    from app.pubmeta import crossref

    path = Path(xsd)
    if not path.is_file():
        raise SystemExit(f"schema file not found: {xsd}")
    sql = (
        "SELECT id, deposit_xml AS xml FROM doi_deposits"
        + (" WHERE id = CAST(:i AS bigint)" if deposit_id else "")
        + " ORDER BY id"
    )
    with make_engine(get_settings()).connect() as conn:
        rows = conn.execute(text(sql), {"i": deposit_id} if deposit_id else {}).all()
    bad = 0
    for r in rows:
        errors = crossref.validate_against_xsd(r.xml, path)
        print(f"{r.id}: {'valid' if not errors else 'INVALID'}")
        for e in errors[:20]:
            print("   ", e)
        bad += bool(errors)
    print(f"{len(rows) - bad} valid, {bad} invalid")
    return 1 if bad or not rows else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="jeted")
    sub = ap.add_subparsers(dest="cmd", required=True)
    j = sub.add_parser("create-journal")
    j.add_argument("--code", required=True, help="2-8 capital letters, e.g. JETED")
    j.add_argument("--name", required=True)
    c = sub.add_parser("create-admin")
    c.add_argument("--email", required=True)
    c.add_argument("--name", required=True)
    c.add_argument("--affiliation", default="University of Kigali")
    w = sub.add_parser("worker", help="run the background worker (mail, reminders, expiry, rescan, cleanup)")
    w.add_argument("--once", action="store_true", help="run every job once and exit (for cron / a systemd timer)")
    w.add_argument("--only", help="comma-separated subset of: mail,reminders,expiry,rescan,cleanup")
    b = sub.add_parser("record-bounce", help="mark a queued/sent message as bounced (until a provider webhook exists)")
    b.add_argument("--id", type=int, help="email_outbox id")
    b.add_argument("--provider-message-id")
    cb = sub.add_parser("clear-bounce", help="the address works again: lift the mail suppression")
    cb.add_argument("--email", required=True)
    v = sub.add_parser("validate-crossref", help="validate stored Crossref deposits against the official XSD file")
    v.add_argument("--xsd", required=True, help="path to the Crossref schema (crossref5.3.1.xsd) and its imports")
    v.add_argument("--deposit", help="only this deposit id")
    args = ap.parse_args(argv)
    if args.cmd == "validate-crossref":
        return run_validate_crossref(args.xsd, args.deposit)
    if args.cmd == "worker":
        return run_worker(args.once, args.only)
    if args.cmd in ("record-bounce", "clear-bounce"):
        return run_bounce_command(args)
    if args.cmd == "create-journal":
        print("created journal", create_journal(get_settings(), code=args.code, name=args.name))
        return 0
    password = os.environ.get("JETED_NEW_PASSWORD") or getpass.getpass("Password: ")
    uid = create_user(get_settings(), email=args.email, name=args.name, affiliation=args.affiliation, password=password)
    print(f"created admin {uid}; MFA enrolment is required at first sign-in")
    return 0


if __name__ == "__main__":
    sys.exit(main())

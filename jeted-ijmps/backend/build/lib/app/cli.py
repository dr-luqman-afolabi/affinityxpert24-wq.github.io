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
    args = ap.parse_args(argv)
    if args.cmd == "create-journal":
        print("created journal", create_journal(get_settings(), code=args.code, name=args.name))
        return 0
    password = os.environ.get("JETED_NEW_PASSWORD") or getpass.getpass("Password: ")
    uid = create_user(get_settings(), email=args.email, name=args.name, affiliation=args.affiliation, password=password)
    print(f"created admin {uid}; MFA enrolment is required at first sign-in")
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Shared test helpers (accounts, TOTP, sessions)."""

from __future__ import annotations

import time
import uuid
from datetime import UTC, datetime

import psycopg
import pyotp

from app.security import csrf_for, encrypt_secret, hash_password, new_token, token_hash

PASSWORD = "Correct-Horse-Battery-Staple-9"
SECRET_KEY = "dev-only-secret-not-for-production-use-0123456789"


def journal_id(admin: psycopg.Connection) -> uuid.UUID:
    return admin.execute("SELECT id FROM journals WHERE code = 'JETED'").fetchone()[0]


def make_account(
    admin: psycopg.Connection, *roles: str, verified: bool = True, mfa: bool = False, mfa_key: str | None = None
) -> dict[str, object]:
    """Create a user directly in the DB. With mfa=True a known TOTP secret is stored encrypted, exactly as the API would."""
    from app.config import DEV_MFA_KEY

    email = f"{(roles or ('user',))[0]}-{uuid.uuid4().hex[:8]}@example.org"
    uid = admin.execute(
        "INSERT INTO users (email, name, affiliation, password_hash, email_verified_at) VALUES (%s,'Test Person','Test University',%s, %s) RETURNING id",
        (email, hash_password(PASSWORD), datetime.now(UTC) if verified else None),
    ).fetchone()[0]
    j = journal_id(admin)
    for r in roles:
        admin.execute(
            "INSERT INTO journal_roles (user_id, journal_id, role) VALUES (%s,%s,%s::journal_role)", (uid, j, r)
        )
    secret = None
    if mfa:
        secret = pyotp.random_base32()
        admin.execute(
            "UPDATE users SET mfa_secret_enc = %s, mfa_enabled_at = now() WHERE id = %s",
            (encrypt_secret(mfa_key or DEV_MFA_KEY, secret, uid.bytes), uid),
        )
    return {"id": uid, "email": email, "password": PASSWORD, "secret": secret}


def totp_now(secret: str, offset_steps: int = 0) -> str:
    return pyotp.TOTP(secret).at(int(time.time()) + 30 * offset_steps)


def direct_session(admin: psycopg.Connection, user_id: uuid.UUID, mfa_passed: bool = True) -> tuple[str, str]:
    """Insert a session row directly; returns (cookie token, csrf token)."""
    token = new_token()
    admin.execute(
        "INSERT INTO sessions (id_hash, user_id, expires_at, idle_expires_at, mfa_passed) VALUES (%s,%s, now() + interval '1 hour', now() + interval '1 hour', %s)",
        (token_hash(token), user_id, mfa_passed),
    )
    return token, csrf_for(SECRET_KEY, token)

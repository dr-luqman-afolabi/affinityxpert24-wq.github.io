"""Authentication: register, verify email, login (+MFA), sessions, ORCID link. Implements openapi.yaml /auth/* and /me."""

from __future__ import annotations

import uuid
from typing import Annotated
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import Connection, text
from sqlalchemy.exc import IntegrityError

from app import audit
from app.config import Settings
from app.deps import (
    Ctx,
    Journal,
    client_ip,
    get_conn,
    get_journal,
    get_policy_dep,
    get_settings_dep,
    require_session,
    throttle_clear,
    throttle_fail,
    throttle_locked,
)
from app.errors import Problem
from app.mailer import queue_email
from app.orcid import HttpOrcidClient, OrcidClient, orcid_valid
from app.policy import Policy
from app.security import (
    csrf_for,
    decrypt_secret,
    dummy_hash,
    encrypt_secret,
    hash_password,
    needs_rehash,
    new_recovery_codes,
    new_token,
    new_totp_secret,
    password_problems,
    recovery_hash,
    token_hash,
    totp_match,
    totp_uri,
    verify_password,
)

router = APIRouter()
GENERIC_REGISTER = {"status": "accepted"}  # identical whether or not the email already exists (no account enumeration)


class RegisterRequest(BaseModel):
    name: str = Field(min_length=2, max_length=200)
    email: EmailStr
    password: str = Field(max_length=256)
    affiliation: str = Field(min_length=2, max_length=300)
    orcid: str | None = None
    role: str = Field(default="author", pattern="^(author|reviewer)$")  # never anything more privileged
    keywords: list[str] = Field(default_factory=list, max_length=20)
    accept_terms: bool


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(max_length=256)


class TokenRequest(BaseModel):
    token: str = Field(min_length=10, max_length=200)


class MfaVerifyRequest(BaseModel):
    code: str | None = Field(default=None, max_length=10)
    recovery_code: str | None = Field(default=None, max_length=40)


class MfaConfirmRequest(BaseModel):
    code: str = Field(max_length=10)


def _roles(conn: Connection, user_id: uuid.UUID, journal: Journal) -> frozenset[str]:
    return frozenset(
        r[0]
        for r in conn.execute(
            text("SELECT role::text FROM journal_roles WHERE user_id=:u AND journal_id=:j"),
            {"u": user_id, "j": journal.id},
        )
    )


def _issue_session(
    conn: Connection, response: Response, request: Request, settings: Settings, user_id: uuid.UUID, mfa_passed: bool
) -> tuple[str, str]:
    """Create a fresh session (new random id every time = rotation). Returns (token, csrf)."""
    token = new_token()
    conn.execute(
        text(
            "INSERT INTO sessions (id_hash, user_id, expires_at, idle_expires_at, mfa_passed, ip, user_agent) "
            "VALUES (:h, :u, now() + make_interval(hours => :mx), now() + make_interval(mins => :idle), :m, CAST(:ip AS inet), :ua)"
        ),
        {
            "h": token_hash(token),
            "u": user_id,
            "mx": settings.session_max_hours,
            "idle": settings.session_idle_minutes,
            "m": mfa_passed,
            "ip": client_ip(request),
            "ua": (request.headers.get("user-agent") or "")[:300] or None,
        },
    )
    response.set_cookie(
        settings.cookie_name,
        token,
        max_age=settings.session_max_hours * 3600,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/",
    )
    return token, csrf_for(settings.secret_key, token)


def _revoke(conn: Connection, session_hash: bytes) -> None:
    conn.execute(
        text("UPDATE sessions SET revoked_at = now() WHERE id_hash = :h AND revoked_at IS NULL"), {"h": session_hash}
    )


def _user_json(ctx: Ctx) -> dict[str, object]:
    return {
        "id": str(ctx.user_id),
        "name": ctx.name,
        "email": ctx.email,
        "roles": sorted(ctx.roles),
        "journal": ctx.journal.code,
    }


# ---------------------------------------------------------------- register / verify
@router.post("/auth/register", status_code=202)
def register(
    body: RegisterRequest,
    request: Request,
    conn: Connection = Depends(get_conn),
    journal: Journal = Depends(get_journal),
    settings: Settings = Depends(get_settings_dep),
) -> dict[str, str]:
    ip = client_ip(request)
    key = f"reg:{ip}"
    if (wait := throttle_locked(conn, [key])) is not None:
        raise Problem(429, "rate_limited", "Too many attempts. Try again later.", headers={"Retry-After": str(wait)})
    throttle_fail(
        conn, key, limit=10, base=600, cap=3600, window=3600
    )  # every attempt counts: 10 registrations/hour/IP
    conn.commit()
    if not body.accept_terms:
        raise Problem(422, "terms_required", "You must accept the terms and the research-integrity declaration.")
    if body.password and (problems := password_problems(body.password, body.email, body.name)):
        raise Problem(422, "weak_password", "Password rejected.", problems=problems)
    if body.orcid and not orcid_valid(body.orcid):
        raise Problem(422, "invalid_orcid", "That ORCID iD is not valid (check digit mismatch).")
    email = body.email.lower()
    pw_hash = hash_password(body.password)  # always hash, so timing does not reveal whether the email exists
    existing = conn.execute(text("SELECT id FROM users WHERE email = :e"), {"e": email}).first()
    if existing is not None:
        queue_email(
            conn,
            to_address=email,
            to_user_id=existing.id,
            template="account_exists",
            subject="Your JETED account",
            body=f"Someone tried to register this address. If it was you, sign in at {settings.public_base_url}/ (or reset your password). If not, ignore this message.",
        )
        audit.record(
            conn,
            action="auth.register",
            entity=f"user:{existing.id}",
            actor_id=None,
            actor_role="public",
            journal_id=journal.id,
            detail={"duplicate": True},
            ip=ip,
        )
        conn.commit()
        return GENERIC_REGISTER
    try:
        uid = conn.execute(
            text(
                "INSERT INTO users (email, name, affiliation, orcid, password_hash, password_changed_at) VALUES (:e,:n,:a,:o,:p, now()) RETURNING id"
            ),
            {"e": email, "n": body.name.strip(), "a": body.affiliation.strip(), "o": body.orcid or None, "p": pw_hash},
        ).scalar_one()
    except IntegrityError:  # lost a race with a concurrent identical registration
        conn.rollback()
        return GENERIC_REGISTER
    conn.execute(
        text("INSERT INTO journal_roles (user_id, journal_id, role) VALUES (:u,:j,CAST(:r AS journal_role))"),
        {"u": uid, "j": journal.id, "r": body.role},
    )
    if body.role == "reviewer":
        conn.execute(
            text("INSERT INTO reviewer_profiles (user_id, keywords) VALUES (:u, :k)"),
            {"u": uid, "k": [k.strip() for k in body.keywords if k.strip()]},
        )
    token = new_token()
    conn.execute(
        text(
            "INSERT INTO email_tokens (token_hash, user_id, purpose, expires_at) VALUES (:h,:u,'verify_email', now() + make_interval(hours => :t))"
        ),
        {"h": token_hash(token), "u": uid, "t": settings.email_token_hours},
    )
    queue_email(
        conn,
        to_address=email,
        to_user_id=uid,
        template="verify_email",
        subject="Verify your email — UoK Journals",
        body=f"Open this link to verify your email (valid {settings.email_token_hours} hours):\n{settings.public_base_url}/verify?token={token}",
    )
    audit.record(
        conn,
        action="auth.register",
        entity=f"user:{uid}",
        actor_id=uid,
        actor_role=body.role,
        journal_id=journal.id,
        detail={"role": body.role, "orcid_verified": False},
        ip=ip,
    )
    conn.commit()
    return GENERIC_REGISTER


@router.post("/auth/verify-email", status_code=204)
def verify_email(
    body: TokenRequest, request: Request, conn: Connection = Depends(get_conn), journal: Journal = Depends(get_journal)
) -> Response:
    row = conn.execute(
        text(
            "UPDATE email_tokens SET used_at = now() WHERE token_hash = :h AND purpose = 'verify_email' AND used_at IS NULL AND expires_at > now() RETURNING user_id"
        ),
        {"h": token_hash(body.token)},
    ).first()
    if row is None:
        raise Problem(400, "invalid_token", "This link is invalid or has expired.")
    conn.execute(
        text("UPDATE users SET email_verified_at = COALESCE(email_verified_at, now()) WHERE id = :u"),
        {"u": row.user_id},
    )
    audit.record(
        conn,
        action="auth.verify",
        entity=f"user:{row.user_id}",
        actor_id=row.user_id,
        actor_role="public",
        journal_id=journal.id,
        ip=client_ip(request),
    )
    conn.commit()
    return Response(status_code=204)


# ---------------------------------------------------------------- login / MFA
@router.post("/auth/login")
def login(
    body: LoginRequest,
    request: Request,
    response: Response,
    conn: Connection = Depends(get_conn),
    journal: Journal = Depends(get_journal),
    settings: Settings = Depends(get_settings_dep),
    policy: Policy = Depends(get_policy_dep),
) -> dict[str, object]:
    ip, email = client_ip(request), body.email.lower()
    ekey, ikey = f"email:{token_hash(email).hex()}", f"ip:{ip}"
    if (wait := throttle_locked(conn, [ekey, ikey])) is not None:
        audit.record(
            conn,
            action="auth.login.locked",
            entity="session",
            actor_id=None,
            actor_role="public",
            journal_id=journal.id,
            ip=ip,
        )
        conn.commit()
        raise Problem(429, "rate_limited", "Too many attempts. Try again later.", headers={"Retry-After": str(wait)})
    user = conn.execute(
        text(
            "SELECT id, password_hash, email_verified_at IS NOT NULL AS verified, status, (mfa_enabled_at IS NOT NULL) AS mfa_enabled FROM users WHERE email = :e"
        ),
        {"e": email},
    ).first()
    ok = (
        verify_password(user.password_hash if user else dummy_hash(), body.password)
        and user is not None
        and user.status == "active"
    )
    if not ok:
        throttle_fail(conn, ekey, limit=5, base=30, cap=900, window=900)
        throttle_fail(conn, ikey, limit=30, base=60, cap=900, window=900)
        audit.record(
            conn,
            action="auth.login.failed",
            entity="session",
            actor_id=None,
            actor_role="public",
            journal_id=journal.id,
            ip=ip,
        )
        conn.commit()
        raise Problem(
            401, "invalid_credentials", "Email or password is incorrect."
        )  # same text for unknown user / wrong password / suspended
    assert user is not None
    if not user.verified:  # only revealed after the password is proven correct
        raise Problem(403, "email_not_verified", "Please verify your email address first.")
    throttle_clear(conn, ekey)
    if needs_rehash(user.password_hash):
        conn.execute(
            text("UPDATE users SET password_hash = :p WHERE id = :u"), {"p": hash_password(body.password), "u": user.id}
        )
    if old := request.cookies.get(settings.cookie_name):  # rotate: the previous cookie's session dies
        _revoke(conn, token_hash(old))
    roles = _roles(conn, user.id, journal)
    needs_enrol = bool(roles & policy.mfa_required_roles) and not user.mfa_enabled
    _, csrf = _issue_session(
        conn, response, request, settings, user.id, mfa_passed=not user.mfa_enabled and not needs_enrol
    )
    state = "mfa_required" if user.mfa_enabled else ("mfa_enrollment_required" if needs_enrol else "ok")
    audit.record(
        conn,
        action="auth.login",
        entity=f"user:{user.id}",
        actor_id=user.id,
        actor_role="public",
        journal_id=journal.id,
        detail={"state": state},
        ip=ip,
        user_agent=request.headers.get("user-agent"),
    )
    conn.commit()
    out: dict[str, object] = {"status": state, "csrf_token": csrf}
    if state == "ok":
        out["user"] = {"id": str(user.id), "roles": sorted(roles)}
    return out


@router.post("/auth/mfa/verify")
def mfa_verify(
    body: MfaVerifyRequest,
    request: Request,
    response: Response,
    ctx: Ctx = Depends(require_session(pending_ok=True)),
    conn: Connection = Depends(get_conn),
    settings: Settings = Depends(get_settings_dep),
) -> dict[str, object]:
    if not ctx.mfa_enabled:
        raise Problem(409, "mfa_not_enrolled", "Multi-factor authentication is not set up for this account.")
    key = f"mfa:{ctx.user_id}"
    if (wait := throttle_locked(conn, [key])) is not None:
        raise Problem(429, "rate_limited", "Too many attempts. Try again later.", headers={"Retry-After": str(wait)})
    u = conn.execute(
        text("SELECT mfa_secret_enc, mfa_last_step FROM users WHERE id = :u FOR UPDATE"), {"u": ctx.user_id}
    ).one()
    good, used_recovery = False, False
    if body.code:
        secret = decrypt_secret(settings.mfa_key, u.mfa_secret_enc, ctx.user_id.bytes)
        step = totp_match(secret, body.code, u.mfa_last_step)
        if step is not None:
            conn.execute(text("UPDATE users SET mfa_last_step = :s WHERE id = :u"), {"s": step, "u": ctx.user_id})
            good = True
    elif body.recovery_code:
        used = conn.execute(
            text(
                "UPDATE recovery_codes SET used_at = now() WHERE user_id = :u AND code_hash = :h AND used_at IS NULL RETURNING 1"
            ),
            {"u": ctx.user_id, "h": recovery_hash(body.recovery_code)},
        ).first()
        good = used_recovery = used is not None
    if not good:
        throttle_fail(conn, key, limit=5, base=30, cap=900, window=900)
        audit.record(
            conn,
            action="auth.mfa.failed",
            entity=f"user:{ctx.user_id}",
            actor_id=ctx.user_id,
            actor_role="public",
            journal_id=ctx.journal.id,
            ip=client_ip(request),
        )
        conn.commit()
        raise Problem(401, "invalid_code", "That code is not valid.")
    throttle_clear(conn, key)
    _revoke(conn, ctx.session_hash)  # privilege change => new session id
    _, csrf = _issue_session(conn, response, request, settings, ctx.user_id, mfa_passed=True)
    audit.record(
        conn,
        action="auth.mfa",
        entity=f"user:{ctx.user_id}",
        actor_id=ctx.user_id,
        actor_role="public",
        journal_id=ctx.journal.id,
        detail={"recovery_code_used": used_recovery},
        ip=client_ip(request),
    )
    conn.commit()
    return {"status": "ok", "csrf_token": csrf}


@router.post("/auth/mfa/enroll")
def mfa_enroll(
    request: Request,
    ctx: Ctx = Depends(require_session(pending_ok=True)),
    conn: Connection = Depends(get_conn),
    settings: Settings = Depends(get_settings_dep),
) -> dict[str, str]:
    if ctx.mfa_enabled:
        raise Problem(409, "mfa_already_enabled", "Multi-factor authentication is already enabled.")
    secret = new_totp_secret()
    conn.execute(
        text("UPDATE users SET mfa_pending_secret_enc = :s WHERE id = :u"),
        {"s": encrypt_secret(settings.mfa_key, secret, ctx.user_id.bytes), "u": ctx.user_id},
    )
    audit.record(
        conn,
        action="auth.mfa.enroll",
        entity=f"user:{ctx.user_id}",
        actor_id=ctx.user_id,
        actor_role="public",
        journal_id=ctx.journal.id,
        ip=client_ip(request),
    )
    conn.commit()
    return {
        "secret": secret,
        "otpauth_uri": totp_uri(secret, ctx.email),
    }  # shown once; only the encrypted form is stored


@router.post("/auth/mfa/confirm")
def mfa_confirm(
    body: MfaConfirmRequest,
    request: Request,
    response: Response,
    ctx: Ctx = Depends(require_session(pending_ok=True)),
    conn: Connection = Depends(get_conn),
    settings: Settings = Depends(get_settings_dep),
) -> dict[str, object]:
    if ctx.mfa_enabled:
        raise Problem(409, "mfa_already_enabled", "Multi-factor authentication is already enabled.")
    key = f"mfa:{ctx.user_id}"
    if (wait := throttle_locked(conn, [key])) is not None:
        raise Problem(429, "rate_limited", "Too many attempts. Try again later.", headers={"Retry-After": str(wait)})
    u = conn.execute(
        text("SELECT mfa_pending_secret_enc FROM users WHERE id = :u FOR UPDATE"), {"u": ctx.user_id}
    ).one()
    if u.mfa_pending_secret_enc is None:
        raise Problem(409, "mfa_not_started", "Start enrolment first.")
    step = totp_match(decrypt_secret(settings.mfa_key, u.mfa_pending_secret_enc, ctx.user_id.bytes), body.code)
    if step is None:
        throttle_fail(conn, key, limit=5, base=30, cap=900, window=900)
        conn.commit()
        raise Problem(401, "invalid_code", "That code is not valid.")
    codes = new_recovery_codes()
    conn.execute(
        text(
            "UPDATE users SET mfa_secret_enc = mfa_pending_secret_enc, mfa_pending_secret_enc = NULL, mfa_enabled_at = now(), mfa_last_step = :s WHERE id = :u"
        ),
        {"s": step, "u": ctx.user_id},
    )
    conn.execute(text("DELETE FROM recovery_codes WHERE user_id = :u"), {"u": ctx.user_id})
    for c in codes:
        conn.execute(
            text("INSERT INTO recovery_codes (user_id, code_hash) VALUES (:u, :h)"),
            {"u": ctx.user_id, "h": recovery_hash(c)},
        )
    _revoke(conn, ctx.session_hash)
    _, csrf = _issue_session(conn, response, request, settings, ctx.user_id, mfa_passed=True)
    audit.record(
        conn,
        action="auth.mfa.enabled",
        entity=f"user:{ctx.user_id}",
        actor_id=ctx.user_id,
        actor_role="public",
        journal_id=ctx.journal.id,
        ip=client_ip(request),
    )
    conn.commit()
    return {"status": "ok", "csrf_token": csrf, "recovery_codes": codes}  # shown once; only hashes are stored


# ---------------------------------------------------------------- session info / logout
@router.get("/me")
def me(
    ctx: Ctx = Depends(require_session(pending_ok=True)), settings: Settings = Depends(get_settings_dep)
) -> dict[str, object]:
    out: dict[str, object] = {"status": ctx.state, "csrf_token": csrf_for(settings.secret_key, ctx.session_token)}
    if ctx.state == "ok":
        out["user"] = _user_json(ctx)
    return out


@router.post("/auth/logout", status_code=204)
def logout(
    request: Request,
    response: Response,
    ctx: Ctx = Depends(require_session(pending_ok=True)),
    conn: Connection = Depends(get_conn),
    settings: Settings = Depends(get_settings_dep),
) -> Response:
    _revoke(conn, ctx.session_hash)
    audit.record(
        conn,
        action="auth.logout",
        entity=f"user:{ctx.user_id}",
        actor_id=ctx.user_id,
        actor_role="public",
        journal_id=ctx.journal.id,
        ip=client_ip(request),
    )
    conn.commit()
    out = Response(status_code=204)
    out.delete_cookie(settings.cookie_name, path="/")
    return out


# ---------------------------------------------------------------- password reset / change
class ResetRequest(BaseModel):
    email: EmailStr


class ResetConfirm(BaseModel):
    token: str = Field(min_length=10, max_length=200)
    new_password: str = Field(max_length=256)


class PasswordChange(BaseModel):
    current_password: str = Field(max_length=256)
    new_password: str = Field(max_length=256)


RESET_HOURS = 1


def _revoke_all(conn: Connection, user_id: uuid.UUID) -> None:
    conn.execute(
        text("UPDATE sessions SET revoked_at = now() WHERE user_id = :u AND revoked_at IS NULL"), {"u": user_id}
    )


@router.post("/auth/password-reset/request", status_code=202)
def password_reset_request(
    body: ResetRequest,
    request: Request,
    conn: Connection = Depends(get_conn),
    journal: Journal = Depends(get_journal),
    settings: Settings = Depends(get_settings_dep),
) -> dict[str, str]:
    """Always answers 202 with the same body: whether the address is registered is never revealed.

    Abuse limits count EVERY request (registered or not), so they leak nothing and stop mail-bombing a victim.
    """
    ip, email = client_ip(request), body.email.lower()
    ikey, ekey = f"pwreq:ip:{ip}", f"pwreq:email:{token_hash(email).hex()}"
    if (wait := throttle_locked(conn, [ikey])) is not None:
        raise Problem(429, "rate_limited", "Too many attempts. Try again later.", headers={"Retry-After": str(wait)})
    email_locked = throttle_locked(conn, [ekey]) is not None
    throttle_fail(conn, ikey, limit=20, base=900, cap=3600, window=3600)
    throttle_fail(conn, ekey, limit=5, base=900, cap=3600, window=3600)  # 5 emails/hour per address
    user = (
        None
        if email_locked
        else conn.execute(text("SELECT id FROM users WHERE email = :e AND status = 'active'"), {"e": email}).first()
    )
    if user is not None:
        conn.execute(
            text(
                "UPDATE email_tokens SET used_at = now() WHERE user_id = :u AND purpose = 'reset_password' AND used_at IS NULL"
            ),
            {"u": user.id},
        )  # a newer request invalidates older links
        token = new_token()
        conn.execute(
            text(
                "INSERT INTO email_tokens (token_hash, user_id, purpose, expires_at) "
                "VALUES (:h, :u, 'reset_password', now() + make_interval(hours => :t))"
            ),
            {"h": token_hash(token), "u": user.id, "t": RESET_HOURS},
        )
        queue_email(
            conn,
            to_address=email,
            to_user_id=user.id,
            template="password_reset",
            subject="Reset your password — UoK Journals",
            body=(
                f"Open this link to choose a new password (valid {RESET_HOURS} hour, single use):\n"
                f"{settings.public_base_url}/reset-password?token={token}\n\n"
                "If you did not ask for this, ignore this message: your password has not changed."
            ),
        )
        audit.record(
            conn,
            action="auth.password.reset.request",
            entity=f"user:{user.id}",
            actor_id=user.id,
            actor_role="public",
            journal_id=journal.id,
            ip=ip,
        )
    conn.commit()
    return {"status": "accepted"}


def _set_password(conn: Connection, user_id: uuid.UUID, new_password: str) -> None:
    conn.execute(
        text("UPDATE users SET password_hash = :p, password_changed_at = now() WHERE id = :u"),
        {"p": hash_password(new_password), "u": user_id},
    )


@router.post("/auth/password-reset/confirm", status_code=204)
def password_reset_confirm(
    body: ResetConfirm,
    request: Request,
    conn: Connection = Depends(get_conn),
    journal: Journal = Depends(get_journal),
    settings: Settings = Depends(get_settings_dep),
) -> Response:
    ip = client_ip(request)
    ikey = f"pwconf:ip:{ip}"
    if (wait := throttle_locked(conn, [ikey])) is not None:
        raise Problem(429, "rate_limited", "Too many attempts. Try again later.", headers={"Retry-After": str(wait)})
    row = conn.execute(
        text(
            "SELECT t.user_id, u.email::text AS email, u.name FROM email_tokens t JOIN users u ON u.id = t.user_id "
            "WHERE t.token_hash = :h AND t.purpose = 'reset_password' AND t.used_at IS NULL AND t.expires_at > now() AND u.status = 'active'"
        ),
        {"h": token_hash(body.token)},
    ).first()
    if row is None:
        throttle_fail(conn, ikey, limit=20, base=900, cap=3600, window=3600)
        conn.commit()
        raise Problem(400, "invalid_token", "This link is invalid or has expired.")
    if problems := password_problems(body.new_password, row.email, row.name):
        raise Problem(
            422, "weak_password", "Password rejected.", problems=problems
        )  # token NOT consumed: the user can retry
    conn.execute(text("UPDATE email_tokens SET used_at = now() WHERE token_hash = :h"), {"h": token_hash(body.token)})
    _set_password(conn, row.user_id, body.new_password)
    # Owning the mailbox is proven by the token, so an unverified address is verified too. MFA is deliberately NOT touched.
    conn.execute(
        text("UPDATE users SET email_verified_at = COALESCE(email_verified_at, now()) WHERE id = :u"),
        {"u": row.user_id},
    )
    _revoke_all(conn, row.user_id)
    throttle_clear(
        conn, f"email:{token_hash(row.email).hex()}"
    )  # a lockout from earlier guessing must not outlive the reset
    queue_email(
        conn,
        to_address=row.email,
        to_user_id=row.user_id,
        template="password_changed",
        subject="Your password was changed — UoK Journals",
        body=f"Your password was just changed and all sessions were signed out. If this was not you, contact {settings.mail_from} immediately.",
    )
    audit.record(
        conn,
        action="auth.password.reset",
        entity=f"user:{row.user_id}",
        actor_id=row.user_id,
        actor_role="public",
        journal_id=journal.id,
        ip=ip,
    )
    conn.commit()
    return Response(status_code=204)


@router.post("/auth/password/change")
def password_change(
    body: PasswordChange,
    request: Request,
    response: Response,
    ctx: Ctx = Depends(require_session()),
    conn: Connection = Depends(get_conn),
    settings: Settings = Depends(get_settings_dep),
) -> dict[str, object]:
    key = f"pwchg:{ctx.user_id}"
    if (wait := throttle_locked(conn, [key])) is not None:
        raise Problem(429, "rate_limited", "Too many attempts. Try again later.", headers={"Retry-After": str(wait)})
    stored = conn.execute(text("SELECT password_hash FROM users WHERE id = :u"), {"u": ctx.user_id}).scalar_one()
    if not verify_password(stored, body.current_password):
        throttle_fail(
            conn, key, limit=5, base=30, cap=900, window=900
        )  # a stolen session must not be able to guess the password
        conn.commit()
        raise Problem(401, "invalid_credentials", "Your current password is incorrect.")
    if verify_password(stored, body.new_password):
        raise Problem(422, "same_password", "Choose a password you have not used just now.")
    if problems := password_problems(body.new_password, ctx.email, ctx.name):
        raise Problem(422, "weak_password", "Password rejected.", problems=problems)
    throttle_clear(conn, key)
    _set_password(conn, ctx.user_id, body.new_password)
    _revoke_all(conn, ctx.user_id)  # every other device is signed out; this one continues on a fresh session
    _, csrf = _issue_session(conn, response, request, settings, ctx.user_id, mfa_passed=True)
    queue_email(
        conn,
        to_address=ctx.email,
        to_user_id=ctx.user_id,
        template="password_changed",
        subject="Your password was changed — UoK Journals",
        body=f"Your password was just changed and other sessions were signed out. If this was not you, contact {settings.mail_from} immediately.",
    )
    audit.record(
        conn,
        action="auth.password.change",
        entity=f"user:{ctx.user_id}",
        actor_id=ctx.user_id,
        actor_role="public",
        journal_id=ctx.journal.id,
        ip=client_ip(request),
    )
    conn.commit()
    return {"status": "ok", "csrf_token": csrf}


# ---------------------------------------------------------------- ORCID
def get_orcid_client(settings: Settings = Depends(get_settings_dep)) -> OrcidClient:
    return HttpOrcidClient(settings)


def _orcid_enabled(settings: Settings) -> None:
    if not (settings.orcid_client_id and settings.orcid_client_secret):
        raise Problem(503, "orcid_not_configured", "ORCID sign-in is not configured on this server.")


@router.get("/auth/orcid/start")
def orcid_start(
    request: Request,
    ctx: Ctx = Depends(require_session()),
    conn: Connection = Depends(get_conn),
    settings: Settings = Depends(get_settings_dep),
) -> RedirectResponse:
    _orcid_enabled(settings)
    state = new_token()
    conn.execute(
        text("UPDATE sessions SET orcid_state_hash = :s WHERE id_hash = :h"),
        {"s": token_hash(state), "h": ctx.session_hash},
    )
    conn.commit()
    q = urlencode(
        {
            "client_id": settings.orcid_client_id,
            "response_type": "code",
            "scope": "/authenticate",
            "state": state,
            "redirect_uri": f"{settings.public_base_url}/api/v1/auth/orcid/callback",
        }
    )
    return RedirectResponse(f"{settings.orcid_base_url}/oauth/authorize?{q}", status_code=302)


@router.get("/auth/orcid/callback")
def orcid_callback(
    request: Request,
    code: Annotated[str, Field(max_length=200)] = "",
    state: Annotated[str, Field(max_length=200)] = "",
    ctx: Ctx = Depends(require_session()),
    conn: Connection = Depends(get_conn),
    settings: Settings = Depends(get_settings_dep),
    client: OrcidClient = Depends(get_orcid_client),
) -> RedirectResponse:
    _orcid_enabled(settings)
    ok = conn.execute(
        text("UPDATE sessions SET orcid_state_hash = NULL WHERE id_hash = :h AND orcid_state_hash = :s RETURNING 1"),
        {"h": ctx.session_hash, "s": token_hash(state)},
    ).first()  # single use, bound to THIS session: defeats login-CSRF / account-linking CSRF
    conn.commit()
    if not ok or not code:
        raise Problem(400, "invalid_state", "The ORCID sign-in could not be verified. Start again.")
    try:
        orcid = client.exchange(code, f"{settings.public_base_url}/api/v1/auth/orcid/callback")
    except Exception as exc:  # any provider failure is a 502, never a partial link
        raise Problem(502, "orcid_unavailable", "ORCID did not respond correctly.") from exc
    if not orcid_valid(orcid):
        raise Problem(502, "orcid_unavailable", "ORCID returned an invalid iD.")
    taken = conn.execute(
        text("SELECT 1 FROM users WHERE orcid = :o AND orcid_verified AND id <> :u"), {"o": orcid, "u": ctx.user_id}
    ).first()
    if taken:
        raise Problem(409, "orcid_in_use", "This ORCID iD is already linked to another account.")
    conn.execute(
        text("UPDATE users SET orcid = :o, orcid_verified = true WHERE id = :u"), {"o": orcid, "u": ctx.user_id}
    )
    audit.record(
        conn,
        action="auth.orcid.link",
        entity=f"user:{ctx.user_id}",
        actor_id=ctx.user_id,
        actor_role="public",
        journal_id=ctx.journal.id,
        detail={"orcid": orcid},
        ip=client_ip(request),
    )
    conn.commit()
    return RedirectResponse(f"{settings.public_base_url}/profile?orcid=linked", status_code=302)

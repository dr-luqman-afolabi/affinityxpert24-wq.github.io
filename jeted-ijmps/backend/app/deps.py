"""Request plumbing: DB unit of work, session lookup, MFA gate, RBAC (`require`), CSRF, brute-force throttling."""

from __future__ import annotations

import ipaddress
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field

from fastapi import Depends, Request
from sqlalchemy import Connection, text

from app.config import Settings
from app.errors import Problem
from app.policy import Policy
from app.security import csrf_ok, token_hash

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def get_settings_dep(request: Request) -> Settings:
    return request.app.state.settings  # type: ignore[no-any-return]


def get_policy_dep(request: Request) -> Policy:
    return request.app.state.policy  # type: ignore[no-any-return]


def get_conn(request: Request) -> Iterator[Connection]:
    """One connection per request. Default is ROLLBACK: handlers must call `conn.commit()` explicitly on success.

    (Explicit on purpose: FastAPI may run dependency teardown after the response is sent, which would let a client
    observe an uncommitted write.) The row-level-security journal setting is reset before the connection returns to the pool.
    """
    with request.app.state.engine.connect() as conn:
        try:
            yield conn
        finally:
            conn.rollback()
            conn.execute(text("RESET app.journal_id"))
            conn.commit()


def client_ip(request: Request) -> str | None:
    """The peer address (uvicorn --proxy-headers rewrites it from X-Forwarded-For only for trusted proxies)."""
    host = request.client.host if request.client else None
    try:
        return str(ipaddress.ip_address(host)) if host else None
    except ValueError:
        return None


@dataclass
class Journal:
    id: uuid.UUID
    code: str


def get_journal(
    request: Request, conn: Connection = Depends(get_conn), settings: Settings = Depends(get_settings_dep)
) -> Journal:
    code = (request.headers.get("x-journal") or settings.default_journal).upper()
    row = conn.execute(text("SELECT id, code FROM journals WHERE code = :c"), {"c": code}).first()
    if row is None:
        raise Problem(404, "unknown_journal", "Unknown journal.")
    conn.execute(text("SELECT set_config('app.journal_id', :j, false)"), {"j": str(row.id)})
    return Journal(row.id, row.code)


@dataclass
class Ctx:
    user_id: uuid.UUID
    email: str
    name: str
    session_hash: bytes
    session_token: str
    mfa_passed: bool
    mfa_enabled: bool
    roles: frozenset[str]
    journal: Journal
    mfa_required: bool = False
    extra: dict[str, object] = field(default_factory=dict)

    @property
    def state(self) -> str:
        if self.mfa_enabled and not self.mfa_passed:
            return "mfa_required"
        if self.mfa_required and not self.mfa_enabled:
            return "mfa_enrollment_required"
        return "ok"


def load_ctx(request: Request, conn: Connection, settings: Settings, policy: Policy, journal: Journal) -> Ctx | None:
    token = request.cookies.get(settings.cookie_name)
    if not token:
        return None
    row = conn.execute(
        text(
            "SELECT s.id_hash, s.mfa_passed, s.last_seen_at < now() - interval '1 minute' AS stale, "
            "       u.id AS uid, u.email::text AS email, u.name, (u.mfa_enabled_at IS NOT NULL) AS mfa_enabled "
            "FROM sessions s JOIN users u ON u.id = s.user_id "
            "WHERE s.id_hash = :h AND s.revoked_at IS NULL AND s.expires_at > now() AND s.idle_expires_at > now() "
            "  AND u.status = 'active'"
        ),
        {"h": token_hash(token)},
    ).first()
    if row is None:
        return None
    if row.stale:  # sliding idle timeout, written at most once a minute
        conn.execute(
            text(
                "UPDATE sessions SET last_seen_at = now(), idle_expires_at = LEAST(expires_at, now() + make_interval(mins => :m)) WHERE id_hash = :h"
            ),
            {"m": settings.session_idle_minutes, "h": row.id_hash},
        )
        conn.commit()
    roles = frozenset(
        r[0]
        for r in conn.execute(
            text("SELECT role::text FROM journal_roles WHERE user_id = :u AND journal_id = :j"),
            {"u": row.uid, "j": journal.id},
        )
    )
    return Ctx(
        user_id=row.uid,
        email=row.email,
        name=row.name,
        session_hash=bytes(row.id_hash),
        session_token=token,
        mfa_passed=row.mfa_passed,
        mfa_enabled=row.mfa_enabled,
        roles=roles,
        journal=journal,
        mfa_required=bool(roles & policy.mfa_required_roles),
    )


def _check_csrf(request: Request, ctx: Ctx, settings: Settings) -> None:
    if request.method not in SAFE_METHODS and not csrf_ok(
        settings.secret_key, ctx.session_token, request.headers.get("x-csrf-token")
    ):
        raise Problem(403, "csrf", "Missing or invalid CSRF token.")


def require_session(pending_ok: bool = False, any_state: bool = False) -> Callable[..., Ctx]:
    """Authenticated session. By default the user must have passed MFA where it applies.

    pending_ok: also accept a session that still has to complete/enrol MFA (used only by the MFA endpoints and /me, /logout).
    """

    def dep(
        request: Request,
        conn: Connection = Depends(get_conn),
        journal: Journal = Depends(get_journal),
        settings: Settings = Depends(get_settings_dep),
        policy: Policy = Depends(get_policy_dep),
    ) -> Ctx:
        ctx = load_ctx(request, conn, settings, policy, journal)
        if ctx is None:
            raise Problem(401, "unauthenticated", "Sign in required.")
        _check_csrf(request, ctx, settings)
        if not (pending_ok or any_state) and ctx.state != "ok":
            raise Problem(403, ctx.state, "Complete multi-factor authentication first.")
        return ctx

    return dep


def require(permission: str) -> Callable[..., Ctx]:
    """RBAC gate: deny by default; allowed only if one of the user's roles in this journal holds the permission."""
    base = require_session()

    def dep(ctx: Ctx = Depends(base), policy: Policy = Depends(get_policy_dep)) -> Ctx:
        if not any(policy.can(role, permission) for role in ctx.roles):
            raise Problem(403, "forbidden", "You do not have permission for this action.")
        return ctx

    return dep


def require_any(*permissions: str) -> Callable[..., Ctx]:
    """RBAC gate that passes if ANY of the user's roles holds ANY of the permissions (object-level checks still follow)."""
    base = require_session()

    def dep(ctx: Ctx = Depends(base), policy: Policy = Depends(get_policy_dep)) -> Ctx:
        if not any(policy.can(role, perm) for role in ctx.roles for perm in permissions):
            raise Problem(403, "forbidden", "You do not have permission for this action.")
        return ctx

    return dep


# ---------------- brute-force throttling (PostgreSQL-backed; shared by every API worker) ----------------
def throttle_locked(conn: Connection, keys: list[str]) -> int | None:
    """Seconds until the earliest unlock if ANY key is currently locked, else None."""
    row = conn.execute(
        text(
            "SELECT max(extract(epoch FROM locked_until - now())) AS s FROM login_throttle WHERE key = ANY(:k) AND locked_until > now()"
        ),
        {"k": keys},
    ).first()
    return None if row is None or row.s is None else max(1, int(row.s) + 1)


def throttle_fail(conn: Connection, key: str, *, limit: int, base: int, cap: int, window: int) -> None:
    """Count a failure. From the `limit`-th failure in `window` seconds the key locks, doubling each further failure (up to `cap`)."""
    n = conn.execute(
        text(
            "INSERT INTO login_throttle AS t (key, failures, window_started) VALUES (:k, 1, now()) "
            "ON CONFLICT (key) DO UPDATE SET "
            " failures = CASE WHEN t.window_started < now() - make_interval(secs => :w) AND COALESCE(t.locked_until, now()) <= now() THEN 1 ELSE t.failures + 1 END, "
            " window_started = CASE WHEN t.window_started < now() - make_interval(secs => :w) AND COALESCE(t.locked_until, now()) <= now() THEN now() ELSE t.window_started END "
            "RETURNING failures"
        ),
        {"k": key, "w": window},
    ).scalar_one()
    if n >= limit:
        conn.execute(
            text(
                "UPDATE login_throttle SET locked_until = now() + make_interval(secs => LEAST(:cap, :base * power(2, :n - :limit))) WHERE key = :k"
            ),
            {"k": key, "cap": cap, "base": base, "n": n, "limit": limit},
        )


def throttle_clear(conn: Connection, key: str) -> None:
    conn.execute(text("DELETE FROM login_throttle WHERE key = :k"), {"k": key})

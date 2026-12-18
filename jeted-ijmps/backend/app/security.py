"""Cryptographic primitives: password hashing, tokens, CSRF, TOTP, secret-at-rest encryption, password policy."""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import re
import secrets
from functools import lru_cache
from pathlib import Path

import pyotp
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

# OWASP-recommended argon2id floor (m=19 MiB, t=2, p=1). Tune upward on the production host.
_hasher = PasswordHasher(time_cost=2, memory_cost=19456, parallelism=1)
MIN_PASSWORD_LENGTH = 12
_COMMON = Path(__file__).parent / "data" / "common_passwords.txt"


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(stored: str | None, password: str) -> bool:
    """Constant-ish time: callers pass a dummy hash for unknown users so timing does not reveal existence."""
    if not stored:
        return False
    try:
        return _hasher.verify(stored, password)
    except (VerificationError, InvalidHashError):
        return False


def needs_rehash(stored: str) -> bool:
    return _hasher.check_needs_rehash(stored)


@lru_cache
def dummy_hash() -> str:
    return _hasher.hash("jeted-dummy-password-for-timing")


@lru_cache
def _common_passwords() -> frozenset[str]:
    return frozenset(w.strip().lower() for w in _COMMON.read_text(encoding="utf-8").splitlines() if w.strip())


def password_problems(password: str, email: str = "", name: str = "") -> list[str]:
    """Return human-readable reasons the password is rejected (empty list = acceptable).

    NOTE: the breached-password check here is a LOCAL common-password list only. A k-anonymity (HIBP-style)
    lookup is a planned hardening step and needs outbound network + a privacy decision from the University.
    """
    problems: list[str] = []
    if len(password) < MIN_PASSWORD_LENGTH:
        problems.append(f"Use at least {MIN_PASSWORD_LENGTH} characters.")
    if len(password) > 256:
        problems.append("Use at most 256 characters.")
    if len(set(password)) < 5:
        problems.append("Use more varied characters.")
    low = password.lower()
    if low in _common_passwords() or re.sub(r"[\d\W_]+$", "", low) in _common_passwords():
        problems.append("This password is too common.")
    local = email.split("@")[0].lower()
    if len(local) >= 4 and local in low:
        problems.append("Do not include your email name in the password.")
    for part in name.lower().split():
        if len(part) >= 4 and part in low:
            problems.append("Do not include your name in the password.")
            break
    return problems


def new_token() -> str:
    return secrets.token_urlsafe(32)


def token_hash(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


def csrf_for(secret_key: str, session_token: str) -> str:
    return hmac.new(secret_key.encode(), b"csrf:" + session_token.encode(), hashlib.sha256).hexdigest()


def csrf_ok(secret_key: str, session_token: str, presented: str | None) -> bool:
    return bool(presented) and hmac.compare_digest(csrf_for(secret_key, session_token), presented or "")


# ---- TOTP (RFC 6238) ----
def new_totp_secret() -> str:
    return pyotp.random_base32()


def totp_uri(secret: str, email: str, issuer: str = "UoK Journals") -> str:
    return pyotp.TOTP(secret).provisioning_uri(name=email, issuer_name=issuer)


def totp_match(secret: str, code: str, last_step: int | None = None, now: float | None = None) -> int | None:
    """Return the matching 30-second time-step (±1 step of clock drift), or None. A step <= last_step is a replay."""
    if not re.fullmatch(r"\d{6}", code or ""):
        return None
    totp = pyotp.TOTP(secret)
    current = int((now if now is not None else __import__("time").time()) // 30)
    for step in (current - 1, current, current + 1):
        if last_step is not None and step <= last_step:
            continue
        if hmac.compare_digest(totp.generate_otp(step), code):
            return step
    return None


# ---- secrets at rest (AES-256-GCM; key from the secret manager, never in the DB) ----
def _aes(mfa_key_b64: str) -> AESGCM:
    key = base64.b64decode(mfa_key_b64)
    if len(key) != 32:
        raise ValueError("mfa_key must decode to 32 bytes")
    return AESGCM(key)


def encrypt_secret(mfa_key_b64: str, plaintext: str, aad: bytes) -> bytes:
    nonce = os.urandom(12)
    return nonce + _aes(mfa_key_b64).encrypt(nonce, plaintext.encode(), aad)


def decrypt_secret(mfa_key_b64: str, blob: bytes, aad: bytes) -> str:
    return _aes(mfa_key_b64).decrypt(bytes(blob[:12]), bytes(blob[12:]), aad).decode()


def new_recovery_codes(n: int = 10) -> list[str]:
    return ["-".join(secrets.token_hex(2) for _ in range(3)) for _ in range(n)]  # e.g. 3f9a-01bc-77de (48 bits)


def recovery_hash(code: str) -> bytes:
    return hashlib.sha256(code.strip().lower().encode()).digest()

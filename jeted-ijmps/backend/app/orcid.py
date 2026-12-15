"""ORCID: iD checksum (ISO 7064 mod 11-2) and the OAuth client.

`orcid_verified` is only ever set from a successful OAuth callback — never from typed text.
The real exchange is UNVERIFIED against live ORCID (needs University-registered client credentials); tests use a fake client.
"""

from __future__ import annotations

import re
from typing import Protocol

import httpx

from app.config import Settings


def orcid_valid(value: str) -> bool:
    if not re.fullmatch(r"\d{4}-\d{4}-\d{4}-\d{3}[\dX]", value or ""):
        return False
    digits = value.replace("-", "")
    total = 0
    for ch in digits[:15]:
        total = (total + int(ch)) * 2
    result = (12 - total % 11) % 11
    return digits[15] == ("X" if result == 10 else str(result))


class OrcidClient(Protocol):
    def exchange(self, code: str, redirect_uri: str) -> str:
        """Exchange an authorisation code for the authenticated user's ORCID iD (e.g. 0000-0002-1825-0097)."""
        ...


class HttpOrcidClient:
    def __init__(self, settings: Settings) -> None:
        self._s = settings

    def exchange(self, code: str, redirect_uri: str) -> str:
        r = httpx.post(
            f"{self._s.orcid_base_url}/oauth/token",
            data={
                "client_id": self._s.orcid_client_id,
                "client_secret": self._s.orcid_client_secret,
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": redirect_uri,
            },
            headers={"Accept": "application/json"},
            timeout=10,
        )
        r.raise_for_status()
        return str(r.json()["orcid"])

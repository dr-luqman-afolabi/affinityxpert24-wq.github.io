"""ROR identifiers (https://ror.org): the 9-character id, checked offline.

A ROR id is `0` + six Crockford base32 characters + two check digits. The check digits are `98 - (value * 100 mod 97)` where `value`
is the six characters read as a base32 number (ISO 7064 mod 97-10). Checked here against eight published ids (Harvard, MIT, Oxford,
Stanford, Cambridge, the University of Rwanda and others). This catches typing slips; it does NOT prove the id exists or belongs to the
institution named: that needs a lookup in the ROR registry, which this system does not make.

The database stores the bare id; `url()` gives the form Crossref and Scholar expect.
"""

from __future__ import annotations

import re

_ALPHABET = "0123456789abcdefghjkmnpqrstvwxyz"  # Crockford base32 without i, l, o, u
_FORM = re.compile(r"^0[0-9a-hjkmnp-tv-z]{6}[0-9]{2}$")
_PREFIX = re.compile(r"^(?:https?://)?(?:www\.)?ror\.org/", re.IGNORECASE)


def normalise(value: str) -> str | None:
    """The bare lower-case id from `0abc12d34`, `ror.org/0abc12d34` or `https://ror.org/0abc12d34`; None if not a ROR id."""
    v = _PREFIX.sub("", (value or "").strip()).strip("/").lower()
    if not _FORM.fullmatch(v):
        return None
    number = 0
    for ch in v[1:7]:
        number = number * 32 + _ALPHABET.index(ch)
    return v if int(v[7:]) == 98 - (number * 100) % 97 else None


def url(ror_id: str) -> str:
    return f"https://ror.org/{ror_id}"

"""Single source of truth for workflow and authorisation rules.

Loads backend/policy.json (generated from the approved prototype; CI fails if they drift).
Rules enforced here:
* deny by default;
* the ``system`` (automation) actor may only perform transitions listed in ``system_transitions`` —
  it can never record an editorial decision, reject or withdraw.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

DEFAULT_POLICY_PATH = Path(__file__).resolve().parent.parent / "policy.json"
DECISION_STATES = frozenset({"ACCEPTED", "MINOR_REVISION", "MAJOR_REVISION", "REJECTED"})


@dataclass(frozen=True)
class Policy:
    states: frozenset[str]
    terminal_states: frozenset[str]
    transitions: dict[str, dict[str, frozenset[str]]]
    system_transitions: dict[str, frozenset[str]]
    permissions: dict[str, frozenset[str]]
    mfa_required_roles: frozenset[str]
    declarations: tuple[str, ...]
    abstract_min_chars: int
    keywords_min: int
    max_file_mb: int
    allowed_ext: frozenset[str]
    automation_defaults: dict[str, bool]
    default_deadlines_days: dict[str, int]
    reminder_ladder: tuple[tuple[str, int], ...]
    countries: dict[str, str]
    home_country: str
    article_types: dict[str, bool]  # key -> is research content
    raw: dict[str, object]

    def can(self, role: str, permission: str) -> bool:
        perms = self.permissions.get(role, frozenset())
        return permission in perms or "*" in perms

    def can_transition(self, role: str, from_state: str, to_state: str) -> bool:
        if to_state not in self.transitions.get(from_state, {}):
            return False
        if role == "system":
            return to_state in self.system_transitions.get(from_state, frozenset())
        return role in self.transitions[from_state][to_state]

    def allowed_targets(self, role: str, from_state: str) -> frozenset[str]:
        return frozenset(t for t in self.transitions.get(from_state, {}) if self.can_transition(role, from_state, t))


def load_policy(path: Path | str | None = None) -> Policy:
    data = json.loads(Path(path or DEFAULT_POLICY_PATH).read_text(encoding="utf-8"))
    return Policy(
        states=frozenset(data["states"]),
        terminal_states=frozenset(data["terminal_states"]),
        transitions={f: {t: frozenset(r) for t, r in tos.items()} for f, tos in data["transitions"].items()},
        system_transitions={f: frozenset(t) for f, t in data["system_transitions"].items()},
        permissions={r: frozenset(p) for r, p in data["permissions"].items()},
        mfa_required_roles=frozenset(data["mfa_required_roles"]),
        declarations=tuple(d["key"] for d in data["declarations"]),
        abstract_min_chars=int(data["submission_rules"]["abstract_min_chars"]),
        keywords_min=int(data["submission_rules"]["keywords_min"]),
        max_file_mb=int(data["limits"]["max_file_mb"]),
        allowed_ext=frozenset(data["limits"]["allowed_ext"]),
        automation_defaults={k: bool(v) for k, v in data["automation_defaults"].items()},
        default_deadlines_days=dict(data["default_deadlines_days"]),
        reminder_ladder=tuple((x["step"], int(x["offset_days"])) for x in data["reminder_ladder"]),
        countries=dict(data["countries"]),
        home_country=str(data["home_country"]),
        article_types={t["key"]: bool(t["research"]) for t in data["article_types"]},
        raw=data,
    )


@lru_cache
def get_policy() -> Policy:
    return load_policy()

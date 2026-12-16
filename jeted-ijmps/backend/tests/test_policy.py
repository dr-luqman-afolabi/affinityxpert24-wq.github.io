"""State-machine and permission integrity (pure, no database)."""

from __future__ import annotations

from collections import deque

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.policy import DECISION_STATES, load_policy

P = load_policy()
ROLES = sorted(P.permissions) + ["nobody"]


def test_every_transition_endpoint_is_a_known_state() -> None:
    for frm, tos in P.transitions.items():
        assert frm in P.states
        assert set(tos) <= P.states


def test_terminal_states_have_no_outgoing_transitions() -> None:
    for s in P.terminal_states:
        assert not P.transitions.get(s)


def test_published_is_reachable_from_draft() -> None:
    seen, q = {"DRAFT"}, deque(["DRAFT"])
    while q:
        for nxt in P.transitions.get(q.popleft(), {}):
            if nxt not in seen:
                seen.add(nxt)
                q.append(nxt)
    assert "PUBLISHED" in seen
    assert P.states - seen <= set(), f"unreachable states: {P.states - seen}"


def test_decisions_only_by_editor_or_eic() -> None:
    for frm, tos in P.transitions.items():
        for to, roles in tos.items():
            if to in DECISION_STATES and frm in {"DECISION_PENDING", "IN_REVIEW", "REVISION_SUBMITTED"}:
                assert set(roles) <= {"editor", "eic"}, (frm, to, roles)


def test_system_actor_decides_only_from_decision_pending_and_never_withdraws() -> None:
    """Automatic decisions (migration 0010, app/autodecide.py): the system may reach a decision state from DECISION_PENDING only."""
    for frm in P.states:
        reach = P.allowed_targets("system", frm)
        assert "WITHDRAWN" not in reach, frm
        if frm != "DECISION_PENDING":
            assert not (reach & DECISION_STATES), frm
    assert P.allowed_targets("system", "DECISION_PENDING") == DECISION_STATES


def test_system_transitions_are_a_subset_of_defined_transitions() -> None:
    for frm, tos in P.system_transitions.items():
        assert tos <= set(P.transitions[frm])


@given(frm=st.sampled_from(sorted(P.states)), to=st.sampled_from(sorted(P.states)), role=st.sampled_from(ROLES))
def test_undefined_transition_is_never_allowed(frm: str, to: str, role: str) -> None:
    if to not in P.transitions.get(frm, {}):
        assert not P.can_transition(role, frm, to)


def test_unknown_role_and_permission_denied() -> None:
    assert not P.can("nobody", "decide")
    assert not P.can("author", "decide")
    assert P.can("eic", "publish")
    assert not P.can("admin", "decide")  # admin manages the system, never the science


@pytest.mark.parametrize("perm", ["identity.reviewer", "identity.author"])
def test_admin_has_no_identity_permissions(perm: str) -> None:
    assert not P.can("admin", perm)
    assert not P.can("author", perm)
    assert not P.can("reviewer", perm)


def test_password_policy_data_file_ships_with_the_package() -> None:
    from pathlib import Path

    import app.security as sec

    assert (Path(sec.__file__).parent / "data" / "common_passwords.txt").is_file()
    assert sec.password_problems(
        "password123"
    )  # would raise FileNotFoundError if the data file were missing from an installed package

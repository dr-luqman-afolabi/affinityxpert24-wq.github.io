"""B5 exit criterion (half): small-cell suppression. Pure unit + property tests; no database."""

from __future__ import annotations

from hypothesis import given
from hypothesis import strategies as st

from app.statsafe import K, derived, suppress_table

tables = st.dictionaries(
    st.text("abcdefgh", min_size=1, max_size=3), st.integers(min_value=0, max_value=40), max_size=8
)


def test_documented_examples() -> None:
    cells, total = suppress_table({"2024": 7, "2025": 3, "2026": 9}, 19)
    # 2025 is hidden (3 < 5); with the total shown, 2025 = 19 - 7 - 9 would leak, so the smallest published cell goes too
    assert [(c.label, c.count) for c in cells] == [("2024", None), ("2025", None), ("2026", 9)] and total == 19
    cells, total = suppress_table({"a": 8, "b": 9, "c": 10}, 27)
    assert [c.count for c in cells] == [8, 9, 10] and total == 27  # nothing small: nothing hidden
    cells, total = suppress_table({"a": 1, "b": 2}, 3)
    assert [c.count for c in cells] == [None, None] and total is None  # the whole table is a small cell
    cells, total = suppress_table({"a": 2, "b": 3, "c": 30}, 35)
    assert [c.count for c in cells] == [
        None,
        None,
        30,
    ] and total == 35  # two hidden cells cannot be separated by one subtraction
    cells, _ = suppress_table({"a": 0, "b": 12, "c": 12}, 24)
    assert cells[0].suppressed  # zero is a small cell too


def test_a_statistic_needs_every_count_behind_it() -> None:
    assert derived(0.5, 10, 5) == 0.5
    assert derived(0.5, 10, 4) is None
    assert derived(None, 10) is None
    assert derived(0.5, K - 1) is None


@given(tables)
def test_no_published_count_is_ever_below_k(cells: dict[str, int]) -> None:
    out, _ = suppress_table(cells, sum(cells.values()))
    assert all(c.count is None or c.count >= K for c in out)
    assert [c.label for c in out] == list(cells)  # order and labels preserved


@given(tables)
def test_a_published_total_never_gives_away_a_single_hidden_cell(cells: dict[str, int]) -> None:
    out, total = suppress_table(cells, sum(cells.values()))
    hidden = [c for c in out if c.suppressed]
    if total is not None and out:
        assert len(hidden) != 1, "exactly one hidden cell next to a published total is recoverable by subtraction"


@given(tables)
def test_published_numbers_are_the_true_numbers(cells: dict[str, int]) -> None:
    out, total = suppress_table(cells, sum(cells.values()))
    assert all(c.count is None or c.count == cells[c.label] for c in out)
    assert total is None or total == sum(cells.values())
    if sum(cells.values()) < K:
        assert total is None and all(c.suppressed for c in out)

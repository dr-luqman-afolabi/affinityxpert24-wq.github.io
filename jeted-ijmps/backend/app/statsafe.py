"""Small-cell suppression for anything the public can read (PRD TRK-05: aggregates only, n < 5 suppressed).

Pure functions, no database. The rules, strictest first:

1. A count below `k` (including 0) is never published: it becomes `None` with `suppressed: true`.
2. A statistic derived from counts (a rate, a median) is published only if EVERY count behind it is at least `k`.
3. Differencing: if a table publishes its total and exactly one cell was suppressed, the cell could be recovered as
   total − the others, so the smallest published cell is suppressed as well (complementary suppression). If two or more
   cells were suppressed, one subtraction cannot isolate either of them, and the total may stand.
4. A total that is itself below `k` is suppressed, and then so is every cell (each is smaller than the total).

Nothing here sees a name, a title or a manuscript id: callers pass counts only.
"""

from __future__ import annotations

from dataclasses import dataclass

K = 5


@dataclass(frozen=True)
class Cell:
    label: str
    count: int | None  # None = suppressed

    @property
    def suppressed(self) -> bool:
        return self.count is None


def suppress_table(cells: dict[str, int], total: int | None = None, k: int = K) -> tuple[list[Cell], int | None]:
    """Apply rules 1, 3 and 4 to a one-dimensional table. Returns (cells in the given order, published total or None)."""
    if total is not None and total < k:
        return [Cell(label, None) for label in cells], None
    shown = {label: (n if n >= k else None) for label, n in cells.items()}
    hidden = [label for label, n in shown.items() if n is None]
    if total is not None and len(hidden) == 1:
        published = {label: n for label, n in shown.items() if n is not None}
        if published:
            smallest = min(published, key=lambda label: (published[label], label))
            shown[smallest] = None
    return [Cell(label, n) for label, n in shown.items()], total


def derived(value: float | None, *underlying: int, k: int = K) -> float | None:
    """Rule 2: publish a rate/median only if every count it is built from is at least k."""
    if value is None or any(n < k for n in underlying):
        return None
    return value

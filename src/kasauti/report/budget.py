"""Keep a comment body under a character budget, cutting lists at whole lines."""

from __future__ import annotations

from collections.abc import Callable, Sequence

# Room kept back so an "and N more" line always fits after a cut.
MORE_RESERVE = 64
# GitHub's hard limit on a comment body. Defined here, not in ``kasauti.github`` (which
# re-exports it), so rendering a report never loads the comment client.
GITHUB_BODY_LIMIT = 65_536


def cost(lines: Sequence[str]) -> int:
    """Characters ``lines`` take in the body: each line plus its newline."""
    return sum(len(line) + 1 for line in lines)


class Budget:
    """Characters left for the body. Each line costs its length plus a newline."""

    def __init__(self, limit: int) -> None:
        self.remaining = limit
        # Set when something was left out because it did not fit.
        self.truncated = False

    def fits(self, lines: Sequence[str], reserve: int = MORE_RESERVE) -> bool:
        return cost(lines) + reserve <= self.remaining

    def take(self, lines: Sequence[str]) -> list[str]:
        """Spend on ``lines`` unconditionally (callers checked or reserved room)."""
        self.remaining -= cost(lines)
        return list(lines)


def bounded_lines(
    items: Sequence[str],
    render: Callable[[str], str],
    budget: Budget,
    *,
    cap: int,
    more: Callable[[int], str] = lambda n: f"- and {n} more",
) -> list[str]:
    """Render up to ``cap`` items while they fit; end with an "and N more" line."""
    lines: list[str] = []
    for index, item in enumerate(items):
        line = render(item)
        over_budget = not budget.fits([line])
        if index >= cap or over_budget:
            budget.truncated = budget.truncated or over_budget
            lines.extend(budget.take([more(len(items) - index)]))
            break
        lines.extend(budget.take([line]))
    return lines

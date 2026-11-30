"""List-of-objects matching: a Hungarian assignment and the ``items_match`` check."""

from __future__ import annotations

import math
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from kasauti.checks.base import BaseCheck
from kasauti.checks.text import normalize_text, values_equal
from kasauti.models import Case, CaseOutput, CheckResult, CheckSpec


def _augment(
    cost: list[list[float]], row: int, u: list[float], v: list[float], p: list[int]
) -> None:
    """Add ``row`` (1-based) to the matching held in ``p`` along a shortest augmenting path."""
    cols = len(v) - 1
    way = [0] * (cols + 1)
    minv = [math.inf] * (cols + 1)
    used = [False] * (cols + 1)
    p[0], j0 = row, 0
    while p[j0] != 0:
        used[j0] = True
        i0, delta, j1 = p[j0], math.inf, 0
        for j in range(1, cols + 1):
            if used[j]:
                continue
            reduced = cost[i0 - 1][j - 1] - u[i0] - v[j]
            if reduced < minv[j]:
                minv[j], way[j] = reduced, j0
            if minv[j] < delta:
                delta, j1 = minv[j], j
        for j in range(cols + 1):
            if used[j]:
                u[p[j]] += delta
                v[j] -= delta
            else:
                minv[j] -= delta
        j0 = j1
    while j0:
        j1 = way[j0]
        p[j0] = p[j1]
        j0 = j1


def _assign_wide(cost: list[list[float]]) -> list[tuple[int, int]]:
    """Min-cost assignment when rows <= columns (potentials method, O(n^2 m))."""
    rows, cols = len(cost), len(cost[0])
    u = [0.0] * (rows + 1)
    v = [0.0] * (cols + 1)
    p = [0] * (cols + 1)  # p[j]: 1-based row matched to column j, 0 if none
    for row in range(1, rows + 1):
        _augment(cost, row, u, v, p)
    return sorted((p[j] - 1, j - 1) for j in range(1, cols + 1) if p[j])


def assign(cost: list[list[float]]) -> list[tuple[int, int]]:
    """Pairs ``(row, col)`` minimising total cost; ``min(rows, cols)`` pairs, sorted by row."""
    if not cost or not cost[0]:
        return []
    width = len(cost[0])
    if any(len(r) != width for r in cost):
        raise ValueError("cost matrix must be rectangular")
    if len(cost) <= width:
        return _assign_wide(cost)
    transposed = [[cost[r][c] for r in range(len(cost))] for c in range(width)]
    return sorted((r, c) for c, r in _assign_wide(transposed))


def similarity(a: Any, b: Any) -> float:
    """1.0 for equal keys after normalisation, else a character-level ratio in [0, 1].

    A missing key (``None``) matches nothing.
    """
    if a is None or b is None:
        return 0.0
    if values_equal(a, b):
        return 1.0
    left = normalize_text(a) if isinstance(a, str) else str(a)
    right = normalize_text(b) if isinstance(b, str) else str(b)
    return SequenceMatcher(None, left, right).ratio()


class ItemsMatch(BaseCheck):
    """F1 of output items matched to expected items by their ``key`` field.

    A pair counts when its key similarity reaches ``threshold`` (default 1.0,
    exact after normalisation) and every field listed in ``fields`` is equal.
    A min-cost assignment picks the pairing with the most counting pairs, so
    duplicate or near-duplicate keys cannot steal each other's partners.
    """

    name = "items_match"
    uses_expected = True
    required_params = frozenset({"key"})
    optional_params = frozenset({"threshold", "fields"})

    def __init__(self, spec: CheckSpec, *, root: Path | None = None) -> None:
        super().__init__(spec, root=root)
        self.key = self.param_str("key")
        threshold = self.params.get("threshold", 1.0)
        fields = self.params.get("fields", [])
        if not isinstance(threshold, int | float) or not 0 < threshold <= 1:
            raise ValueError(f"{self.name}: 'threshold' must be in (0, 1]")
        if not isinstance(fields, list) or not all(isinstance(f, str) for f in fields):
            raise ValueError(f"{self.name}: 'fields' must be a list of field names")
        self.threshold = float(threshold)
        self.fields: list[str] = fields

    def _matches(self, got: dict[str, Any], want: dict[str, Any], sim: float) -> bool:
        if sim < self.threshold:
            return False
        return all(f in got and values_equal(got[f], want.get(f)) for f in self.fields)

    def _cost(
        self, got: list[dict[str, Any]], want: list[dict[str, Any]], counts: list[list[bool]]
    ) -> list[list[float]]:
        """Cost 1 for a pair that cannot count; under 1/n in total for pairs that can.

        The assignment therefore maximises the number of counting pairs first and
        only then prefers closer keys among them.
        """
        scale = 1.0 / (max(len(got), len(want)) + 1)
        return [
            [
                scale * (1.0 - similarity(g.get(self.key), w.get(self.key))) if ok else 1.0
                for w, ok in zip(want, row, strict=True)
            ]
            for g, row in zip(got, counts, strict=True)
        ]

    async def _score(self, case: Case, out: CaseOutput) -> CheckResult:
        got, want = self.actual(out), self.expected(case)
        if not isinstance(want, list):
            return self.error("expected value is not a list")
        if not isinstance(got, list):
            return self.result(0.0, "output value is not a list")
        if not got and not want:
            return self.result(1.0, "no items expected or found")
        got_items = [g if isinstance(g, dict) else {} for g in got]
        want_items = [w if isinstance(w, dict) else {} for w in want]
        counts = [
            [self._matches(g, w, similarity(g.get(self.key), w.get(self.key))) for w in want_items]
            for g in got_items
        ]
        pairs = assign(self._cost(got_items, want_items, counts))
        tp = sum(1 for r, c in pairs if counts[r][c])
        if tp == 0:
            return self.result(0.0, f"0 of {len(want)} expected items matched")
        precision, recall = tp / len(got), tp / len(want)
        f1 = 2 * precision * recall / (precision + recall)
        detail = f"{tp} of {len(want)} expected items matched, {len(got)} found"
        return self.result(f1, detail)

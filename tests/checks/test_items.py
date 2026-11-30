from __future__ import annotations

import itertools
import random
from collections.abc import Awaitable, Callable

import pytest

from kasauti.checks.items import assign
from kasauti.models import Case, CaseOutput, CheckResult

ScoreFn = Callable[..., Awaitable[CheckResult]]


def _total(cost: list[list[float]], pairs: list[tuple[int, int]]) -> float:
    return sum(cost[r][c] for r, c in pairs)


def test_assignment_equals_brute_force_on_200_seeded_6x6() -> None:
    rng = random.Random(20261130)
    for _ in range(200):
        cost = [[rng.uniform(0, 10) for _ in range(6)] for _ in range(6)]
        pairs = assign(cost)
        assert sorted(r for r, _ in pairs) == list(range(6))
        assert sorted(c for _, c in pairs) == list(range(6))
        best = min(
            sum(cost[r][perm[r]] for r in range(6)) for perm in itertools.permutations(range(6))
        )
        assert _total(cost, pairs) == pytest.approx(best)


def test_assignment_integer_ties_match_brute_force() -> None:
    rng = random.Random(7)
    for _ in range(50):
        cost = [[float(rng.randint(0, 2)) for _ in range(5)] for _ in range(5)]
        best = min(
            sum(cost[r][perm[r]] for r in range(5)) for perm in itertools.permutations(range(5))
        )
        assert _total(cost, assign(cost)) == pytest.approx(best)


@pytest.mark.parametrize(("rows", "cols"), [(2, 4), (4, 2)])
def test_assignment_rectangular(rows: int, cols: int) -> None:
    rng = random.Random(rows * 10 + cols)
    cost = [[rng.uniform(0, 5) for _ in range(cols)] for _ in range(rows)]
    pairs = assign(cost)
    assert len(pairs) == min(rows, cols)
    assert len({r for r, _ in pairs}) == len(pairs)
    assert len({c for _, c in pairs}) == len(pairs)
    small, large = min(rows, cols), max(rows, cols)
    best = min(
        sum(cost[i][perm[i]] if rows <= cols else cost[perm[i]][i] for i in range(small))
        for perm in itertools.permutations(range(large), small)
    )
    assert _total(cost, pairs) == pytest.approx(best)


def test_assignment_empty() -> None:
    assert assign([]) == []
    assert assign([[], []]) == []


def test_assignment_rejects_ragged() -> None:
    with pytest.raises(ValueError, match="rectangular"):
        assign([[1.0, 2.0], [1.0]])


def _items(*names: str) -> list[dict[str, object]]:
    return [{"name": n, "qty": 1} for n in names]


async def test_items_match_f1(run_check: ScoreFn) -> None:
    case = Case(id="c1", input={}, expected={"items": _items("Rice", "Dal", "Ghee")})
    out = CaseOutput(case_id="c1", trial=0, output={"items": _items("dal", "rice ", "Salt", "Oil")})
    result = await run_check({"check": "items_match", "field": "items", "key": "name"}, case, out)
    # tp = 2, precision 2/4, recall 2/3, F1 = 4/7
    assert result.score == pytest.approx(4 / 7)
    assert not result.passed
    assert "2 of 3" in result.detail


async def test_items_match_perfect_and_both_empty(run_check: ScoreFn) -> None:
    spec = {"check": "items_match", "field": "items", "key": "name"}
    case = Case(id="c1", input={}, expected={"items": _items("A", "B")})
    out = CaseOutput(case_id="c1", trial=0, output={"items": _items("b", "a")})
    assert (await run_check(spec, case, out)).score == 1.0
    empty = Case(id="c1", input={}, expected={"items": []})
    res = await run_check(spec, empty, CaseOutput(case_id="c1", trial=0, output={"items": []}))
    assert res.score == 1.0
    assert res.passed


async def test_items_match_fuzzy_threshold_and_fields(run_check: ScoreFn) -> None:
    spec = {
        "check": "items_match",
        "field": "items",
        "key": "name",
        "threshold": 0.8,
        "fields": ["qty"],
    }
    case = Case(
        id="c1",
        input={},
        expected={"items": [{"name": "Basmati rice", "qty": 2}, {"name": "Toor dal", "qty": 1}]},
    )
    out = CaseOutput(
        case_id="c1",
        trial=0,
        output={"items": [{"name": "Basmati rice.", "qty": 2}, {"name": "Toor dal", "qty": 3}]},
    )
    result = await run_check(spec, case, out)
    assert result.score == pytest.approx(0.5)


async def test_items_match_duplicate_keys_pair_by_fields(run_check: ScoreFn) -> None:
    spec = {"check": "items_match", "field": "items", "key": "name", "fields": ["qty"]}
    want = [{"name": "Milk", "qty": 1}, {"name": "Milk", "qty": 2}]
    got = [{"name": "Milk", "qty": 2}, {"name": "Milk", "qty": 1}]
    case = Case(id="c1", input={}, expected={"items": want})
    out = CaseOutput(case_id="c1", trial=0, output={"items": got})
    assert (await run_check(spec, case, out)).score == 1.0


async def test_items_match_fuzzy_pairs_do_not_crowd_out_matches(run_check: ScoreFn) -> None:
    spec = {"check": "items_match", "field": "items", "key": "name", "threshold": 0.6}
    # "abcdeY" clears the threshold against both expected names; it must take its exact twin.
    want = [{"name": "abcdeX"}, {"name": "abcdeY"}]
    got = [{"name": "abcdeY"}, {"name": "zzzzzz"}]
    case = Case(id="c1", input={}, expected={"items": want})
    out = CaseOutput(case_id="c1", trial=0, output={"items": got})
    result = await run_check(spec, case, out)
    assert result.score == pytest.approx(0.5)


async def test_items_match_missing_keys_never_match(run_check: ScoreFn) -> None:
    spec = {"check": "items_match", "field": "items", "key": "name"}
    case = Case(id="c1", input={}, expected={"items": [{"qty": 1}]})
    out = CaseOutput(case_id="c1", trial=0, output={"items": [{"qty": 1}, "junk"]})
    assert (await run_check(spec, case, out)).score == 0.0


async def test_items_match_not_a_list_scores_zero(run_check: ScoreFn) -> None:
    case = Case(id="c1", input={}, expected={"items": _items("A")})
    out = CaseOutput(case_id="c1", trial=0, output={"items": "A"})
    result = await run_check({"check": "items_match", "field": "items", "key": "name"}, case, out)
    assert result.score == 0.0
    assert "list" in result.detail


def test_items_match_requires_key() -> None:
    from kasauti.checks.registry import build_check
    from kasauti.models import CheckSpec

    with pytest.raises(ValueError, match="key"):
        build_check(CheckSpec(check="items_match", field="items"))

from __future__ import annotations

import copy
import math
import random
from decimal import Decimal
from typing import Any

import pytest

from kasauti.audit.mutators import (
    MUTATORS,
    BlankString,
    DropField,
    PerturbNumber,
    ShiftDate,
    SwapDayMonth,
    TruncateItems,
)
from kasauti.models import CaseOutput
from kasauti.protocols import Mutator
from kasauti.util import MISSING, get_path


def out_of(value: Any) -> CaseOutput:
    return CaseOutput(case_id="c1", trial=0, output=value)


RICH: dict[str, Any] = {
    "total": 12_345,
    "date": "2026-03-04",
    "vendor": "Acme",
    "items": [{"name": "rice", "qty": 2}, {"name": "dal", "qty": 1}],
}


def test_registry_has_every_mutator_with_defaults() -> None:
    assert set(MUTATORS) == {
        "drop_field",
        "perturb_number",
        "shift_date",
        "swap_day_month",
        "truncate_items",
        "blank_string",
    }
    for name, factory in MUTATORS.items():
        mutator = factory()
        assert isinstance(mutator, Mutator)
        assert mutator.name == name


@pytest.mark.parametrize("name", sorted(MUTATORS))
def test_mutators_never_mutate_in_place_and_name_the_path(name: str) -> None:
    original = out_of(copy.deepcopy(RICH))
    before = copy.deepcopy(original.output)
    mutation = MUTATORS[name]().mutate(original, random.Random(3))
    assert mutation is not None
    assert original.output == before
    assert mutation.output.output != before
    assert mutation.output.case_id == "c1"
    root = mutation.path.split(".")[0]
    assert root in RICH


@pytest.mark.parametrize("name", sorted(MUTATORS))
def test_apply_returns_the_output_unchanged_when_nothing_applies(name: str) -> None:
    empty = out_of({})
    assert MUTATORS[name]().mutate(empty, random.Random(0)) is None
    assert MUTATORS[name]().apply(empty, random.Random(0)) == empty


def test_apply_returns_the_mutated_output() -> None:
    mutated = DropField().apply(out_of({"a": 1}), random.Random(0))
    assert mutated.output == {}


def test_drop_field_removes_one_key() -> None:
    mutation = DropField().mutate(out_of({"a": 1, "b": {"c": 2}}), random.Random(1))
    assert mutation is not None
    assert get_path(mutation.output.output, mutation.path) is MISSING


@pytest.mark.parametrize("value", [12_345, 1, 0, -50, 99])
def test_one_percent_of_integer_money_stays_integer_and_changes(value: int) -> None:
    mutation = PerturbNumber(pct=1).mutate(out_of({"total": value}), random.Random(0))
    assert mutation is not None
    new = mutation.output.output["total"]
    assert type(new) is int
    assert new != value
    assert mutation.path == "total"


def test_one_percent_of_a_large_integer_is_about_one_percent() -> None:
    mutation = PerturbNumber(pct=1).mutate(out_of({"total": 100_000}), random.Random(0))
    assert mutation is not None
    assert abs(mutation.output.output["total"] - 100_000) == 1_000


def test_decimal_money_stays_decimal_and_changes() -> None:
    for value in (Decimal("123.45"), Decimal("0"), Decimal("0.01")):
        mutation = PerturbNumber(pct=1).mutate(out_of({"total": value}), random.Random(0))
        assert mutation is not None
        new = mutation.output.output["total"]
        assert isinstance(new, Decimal)
        assert new != value


def test_floats_change_and_booleans_are_not_numbers() -> None:
    mutation = PerturbNumber(pct=1).mutate(out_of({"score": 0.5}), random.Random(0))
    assert mutation is not None
    assert mutation.output.output["score"] in (0.5 * 1.01, 0.5 * 0.99)
    assert PerturbNumber().mutate(out_of({"ok": True}), random.Random(0)) is None
    zero = PerturbNumber().mutate(out_of(0.0), random.Random(0))
    assert zero is not None
    assert zero.output.output != 0.0
    assert zero.path == "$"


@pytest.mark.parametrize("value", [5e-324, 1.7e308, -1.7e308])
def test_float_perturbation_is_never_a_no_op_or_infinite(value: float) -> None:
    for seed in range(4):
        mutation = PerturbNumber(pct=1).mutate(out_of({"x": value}), random.Random(seed))
        assert mutation is not None
        new = mutation.output.output["x"]
        assert new != value
        assert math.isfinite(new)


def test_perturb_number_rejects_a_non_positive_percentage() -> None:
    with pytest.raises(ValueError, match="pct"):
        PerturbNumber(pct=0)


@pytest.mark.parametrize(
    ("value", "days", "expected"),
    [
        ("2026-03-04", 1, ("2026-03-05", "2026-03-03")),
        ("2026-12-31T10:00:00Z", 1, ("2027-01-01T10:00:00Z", "2026-12-30T10:00:00Z")),
        ("04/03/2026", 2, ("06/03/2026", "02/03/2026")),
    ],
)
def test_shift_date_keeps_the_format(value: str, days: int, expected: tuple[str, str]) -> None:
    mutation = ShiftDate(days=days).mutate(out_of({"d": value}), random.Random(0))
    assert mutation is not None
    assert mutation.output.output["d"] in expected


def test_shift_date_ignores_text_that_is_not_a_date() -> None:
    assert ShiftDate().mutate(out_of({"d": "2026-02-31", "e": "hello"}), random.Random(0)) is None
    with pytest.raises(ValueError, match="days"):
        ShiftDate(days=0)


@pytest.mark.parametrize(
    ("value", "expected"),
    [("2026-03-04", "2026-04-03"), ("04/03/2026", "03/04/2026"), ("4-3-2026", "3-4-2026")],
)
def test_swap_day_month(value: str, expected: str) -> None:
    mutation = SwapDayMonth().mutate(out_of({"d": value}), random.Random(0))
    assert mutation is not None
    assert mutation.output.output["d"] == expected


def test_swap_day_month_skips_dates_it_cannot_swap() -> None:
    for value in ("2026-03-03", "2026-03-25"):
        assert SwapDayMonth().mutate(out_of({"d": value}), random.Random(0)) is None


def test_truncate_items_drops_the_last_n() -> None:
    mutation = TruncateItems(n=1).mutate(out_of({"items": [1, 2, 3]}), random.Random(0))
    assert mutation is not None
    assert mutation.output.output == {"items": [1, 2]}
    assert mutation.path == "items"
    assert TruncateItems().mutate(out_of({"items": []}), random.Random(0)) is None
    with pytest.raises(ValueError, match="n"):
        TruncateItems(n=0)


def test_blank_string_blanks_one_string_at_the_root_too() -> None:
    mutation = BlankString().mutate(out_of("hello"), random.Random(0))
    assert mutation is not None
    assert (mutation.output.output, mutation.path) == ("", "$")
    assert BlankString().mutate(out_of({"s": "  "}), random.Random(0)) is None


def test_errored_outputs_are_never_mutated() -> None:
    errored = CaseOutput(case_id="c1", trial=0, error="boom")
    assert DropField().mutate(errored, random.Random(0)) is None


def test_same_rng_seed_gives_the_same_mutation() -> None:
    first = DropField().mutate(out_of(copy.deepcopy(RICH)), random.Random(9))
    second = DropField().mutate(out_of(copy.deepcopy(RICH)), random.Random(9))
    assert first == second

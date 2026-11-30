from __future__ import annotations

import random
from datetime import date

from audit_helpers import make_check

from kasauti.audit.mutators import (
    DropField,
    ShiftDate,
    _parse_date_text,
    delete_at,
    first_difference,
    replace_at,
)
from kasauti.audit.report import MAX_SURVIVOR_ROWS, AuditReport, Survivor, render_audit
from kasauti.audit.runner import touches
from kasauti.models import CaseOutput


def test_first_difference_finds_added_keys_and_resized_lists() -> None:
    assert first_difference({"a": 1}, {"a": 1}) is None
    assert first_difference({"a": 1}, {"a": 1, "b": 2}) == ("b",)
    assert first_difference({"a": [1, 2]}, {"a": [1]}) == ("a",)
    assert first_difference({"a": [1, 2]}, {"a": [1, 3]}) == ("a", 1)
    assert first_difference(1, 1.0) == ()


def test_tree_edits_copy_instead_of_mutating() -> None:
    value = {"items": [{"q": 1}, {"q": 2}]}
    assert delete_at(value, ("items", 0)) == {"items": [{"q": 2}]}
    assert replace_at(value, ("items", 1, "q"), 5) == {"items": [{"q": 1}, {"q": 5}]}
    assert value == {"items": [{"q": 1}, {"q": 2}]}


def test_drop_field_inside_a_list_item() -> None:
    out = CaseOutput(case_id="c", trial=0, output=[{"a": 1}])
    mutation = DropField().mutate(out, random.Random(0))
    assert mutation is not None
    assert (mutation.output.output, mutation.path) == ([{}], "0.a")


def test_shift_date_at_the_end_of_the_calendar_moves_back() -> None:
    out = CaseOutput(case_id="c", trial=0, output="9999-12-31")
    for seed in range(4):
        mutation = ShiftDate().mutate(out, random.Random(seed))
        assert mutation is not None
        assert mutation.output.output in {"9999-12-30"}


def test_parse_date_text_reads_day_first() -> None:
    found = _parse_date_text("31.12.2026 extra")
    assert found is not None
    assert found.when == date(2026, 12, 31)


def test_touches_follows_dotted_paths() -> None:
    total = make_check(check="number_within", field="totals.grand", metric="t")
    assert touches(total, "totals")
    assert touches(total, "totals.grand")
    assert touches(total, "$")
    assert not touches(total, "totals.tax")
    assert touches(make_check(check="regex", pattern="x", metric="r"), "anything")
    assert not touches(make_check(check="tool_called", name="lookup", metric="tc"), "x")


def test_render_caps_the_survivor_table() -> None:
    survivors = [
        Survivor(case_id=f"c{i}", trial=0, mutator="drop_field", path="x", read=False)
        for i in range(MAX_SURVIVOR_ROWS + 3)
    ]
    report = AuditReport(
        killed=0,
        survived=survivors,
        kill_rate=0.0,
        by_check=[],
        null_targets=[],
        broken=False,
        reasons=[],
        seed=0,
    )
    text = render_audit(report)
    assert "And 3 more survivor(s) not shown." in text
    assert f"c{MAX_SURVIVOR_ROWS + 2}" not in text

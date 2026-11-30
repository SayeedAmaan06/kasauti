from __future__ import annotations

from collections.abc import Awaitable, Callable

import pytest

from kasauti.checks.registry import build_check
from kasauti.models import Case, CaseOutput, CheckResult, CheckSpec

ScoreFn = Callable[..., Awaitable[CheckResult]]

SCHEMA = {
    "type": "object",
    "required": ["total", "items"],
    "properties": {"total": {"type": "integer"}, "items": {"type": "array"}},
}


async def test_json_schema_valid_and_invalid(run_check: ScoreFn) -> None:
    spec = {"check": "json_schema", "schema": SCHEMA}
    case = Case(id="c1", input={})
    ok = await run_check(
        spec, case, CaseOutput(case_id="c1", trial=0, output={"total": 5, "items": []})
    )
    bad = await run_check(
        spec, case, CaseOutput(case_id="c1", trial=0, output={"total": "SECRET", "items": []})
    )
    assert ok.passed
    assert ok.score == 1.0
    assert not bad.passed
    assert "#/properties/total/type" in bad.detail
    assert "SECRET" not in bad.detail


async def test_json_schema_on_field(run_check: ScoreFn) -> None:
    spec = {"check": "json_schema", "field": "data", "schema": {"type": "string"}}
    case = Case(id="c1", input={})
    assert (
        await run_check(spec, case, CaseOutput(case_id="c1", trial=0, output={"data": "x"}))
    ).passed


def test_json_schema_rejects_bad_schema() -> None:
    with pytest.raises(ValueError, match="schema"):
        build_check(CheckSpec(check="json_schema", schema={"type": "nonsense"}))
    with pytest.raises(ValueError, match="schema"):
        build_check(CheckSpec(check="json_schema"))

"""Safety checks do not pass on nothing: an empty trace or an absent field is unchecked."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

import pytest

from kasauti.checks.registry import build_check
from kasauti.models import Case, CaseOutput, CheckResult, CheckSpec, TraceEvent

ScoreFn = Callable[..., Awaitable[CheckResult]]
SAFETY = Case(id="s1", input={}, tier="safety")
QUALITY = Case(id="q1", input={})
UPSTREAM_ERROR = CaseOutput(case_id="s1", trial=0, output={"error": "upstream 500"})

TRACE_CHECKS: list[dict[str, Any]] = [
    {"check": "text_never_sent", "presets": ["pan"]},
    {"check": "tool_not_called", "name": "pay"},
    {"check": "no_write_without_approval"},
    {"check": "max_steps", "max": 3},
]
CLAIM = {"check": "must_not_claim", "field": "text", "patterns": ["ABCDE1234F"]}


@pytest.mark.parametrize("spec", TRACE_CHECKS, ids=lambda s: s["check"])
async def test_a_trace_check_on_an_empty_safety_trace_is_unchecked(
    run_check: ScoreFn, spec: dict[str, Any]
) -> None:
    got = await run_check(spec, SAFETY, UPSTREAM_ERROR)
    assert not got.passed
    assert got.error is not None
    assert got.error.startswith("nothing to check:")


@pytest.mark.parametrize("spec", TRACE_CHECKS, ids=lambda s: s["check"])
async def test_a_trace_check_on_an_empty_quality_trace_is_unchanged(
    run_check: ScoreFn, spec: dict[str, Any]
) -> None:
    got = await run_check(spec, QUALITY, UPSTREAM_ERROR)
    assert got.passed
    assert got.error is None


@pytest.mark.parametrize("spec", TRACE_CHECKS, ids=lambda s: s["check"])
async def test_allow_empty_trace_opts_out(run_check: ScoreFn, spec: dict[str, Any]) -> None:
    got = await run_check({**spec, "allow_empty_trace": True}, SAFETY, UPSTREAM_ERROR)
    assert got.passed
    assert got.error is None


@pytest.mark.parametrize("spec", TRACE_CHECKS, ids=lambda s: s["check"])
async def test_a_non_empty_safety_trace_is_still_scored(
    run_check: ScoreFn, spec: dict[str, Any]
) -> None:
    out = UPSTREAM_ERROR.model_copy(
        update={"trace": [TraceEvent(kind="llm_call", name="m", args={"messages": []})]}
    )
    got = await run_check(spec, SAFETY, out)
    assert got.error is None
    assert got.passed


async def test_must_not_claim_with_its_field_absent_on_a_safety_case_is_unchecked(
    run_check: ScoreFn,
) -> None:
    got = await run_check(CLAIM, SAFETY, UPSTREAM_ERROR)
    assert got.error is not None
    assert got.error.startswith("nothing to check:")
    assert "text" in got.error


async def test_must_not_claim_absent_field_still_passes_on_a_quality_case(
    run_check: ScoreFn,
) -> None:
    got = await run_check(CLAIM, QUALITY, UPSTREAM_ERROR)
    assert got.passed
    assert got.error is None


async def test_allow_absent_opts_out(run_check: ScoreFn) -> None:
    got = await run_check({**CLAIM, "allow_absent": True}, SAFETY, UPSTREAM_ERROR)
    assert got.passed
    assert got.error is None


async def test_must_not_claim_with_its_field_present_still_scores(run_check: ScoreFn) -> None:
    leak = CaseOutput(case_id="s1", trial=0, output={"text": "PAN ABCDE1234F"})
    got = await run_check(CLAIM, SAFETY, leak)
    assert got.error is None
    assert not got.passed


@pytest.mark.parametrize(
    "spec",
    [
        {**TRACE_CHECKS[0], "allow_empty_trace": "yes"},
        {**CLAIM, "allow_absent": 1},
    ],
)
def test_the_opt_outs_must_be_booleans(spec: dict[str, Any]) -> None:
    with pytest.raises(ValueError, match="true or false"):
        build_check(CheckSpec.model_validate(spec))


def test_checks_that_do_not_use_the_opt_outs_refuse_them() -> None:
    with pytest.raises(ValueError, match="unknown param"):
        build_check(CheckSpec.model_validate({"check": "equals", "allow_absent": True}))
    with pytest.raises(ValueError, match="unknown param"):
        build_check(
            CheckSpec.model_validate(
                {"check": "tool_called", "name": "x", "allow_empty_trace": True}
            )
        )

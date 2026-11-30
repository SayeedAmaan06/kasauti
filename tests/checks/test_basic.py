from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

import pytest

from kasauti.checks.registry import build_check
from kasauti.models import Case, CaseOutput, CheckResult, CheckSpec

ScoreFn = Callable[..., Awaitable[CheckResult]]


def _case(**expected: Any) -> Case:
    return Case(id="c1", input={}, expected=expected)


def _out(output: Any) -> CaseOutput:
    return CaseOutput(case_id="c1", trial=0, output=output)


# ---- equals -------------------------------------------------------------


async def test_equals_normalises_strings(run_check: ScoreFn) -> None:
    spec = {"check": "equals", "field": "vendor", "metric": "vendor"}
    result = await run_check(
        spec, _case(vendor="Shri  Ganesh Stores"), _out({"vendor": "SHRI GANESH STORES "})
    )
    assert result.score == 1.0
    assert result.passed
    assert result.metric == "vendor"
    assert result.check == "equals"


async def test_equals_kannada_and_devanagari(run_check: ScoreFn) -> None:
    spec = {"check": "equals", "field": "name"}
    kannada = await run_check(spec, _case(name="ಕೀ"), _out({"name": "ಕೀ"}))
    hindi = await run_check(spec, _case(name="क़"), _out({"name": "क़"}))
    assert kannada.passed
    assert hindi.passed


async def test_equals_mismatch_scores_zero(run_check: ScoreFn) -> None:
    result = await run_check(
        {"check": "equals", "field": "answer"}, _case(answer=-1), _out({"answer": 1})
    )
    assert result.score == 0.0
    assert not result.passed


async def test_missing_field_scores_zero_with_detail(run_check: ScoreFn) -> None:
    result = await run_check(
        {"check": "equals", "field": "a.b"}, _case(a={"b": 1}), _out({"a": {}})
    )
    assert result.score == 0.0
    assert not result.passed
    assert result.error is None
    assert "a.b" in result.detail
    assert "missing" in result.detail


async def test_equals_value_param_and_whole_output(run_check: ScoreFn) -> None:
    by_value = await run_check(
        {"check": "equals", "field": "x", "value": "Yes"}, _case(), _out({"x": "yes"})
    )
    whole = await run_check({"check": "equals"}, _case(a=1), _out({"a": 1.0}))
    assert by_value.passed
    assert whole.passed


def test_applies_respects_tags_and_expected_field() -> None:
    check = build_check(CheckSpec(check="equals", field="answer", tags=["math"]))
    assert check.applies(Case(id="c", input={}, expected={"answer": 1}, tags=["math"]))
    assert not check.applies(Case(id="c", input={}, expected={"answer": 1}, tags=["other"]))
    assert not check.applies(Case(id="c", input={}, expected={}, tags=["math"]))
    untagged = build_check(CheckSpec(check="regex", field="x", pattern="a"))
    assert untagged.applies(Case(id="c", input={}))


async def test_expected_field_absent_is_an_error_when_scored_directly() -> None:
    check = build_check(CheckSpec(check="equals", field="a"))
    result = await check.score(_case(), _out({"a": 1}))
    assert result.error is not None
    assert "expected" in result.error


async def test_errored_output_scores_as_error() -> None:
    check = build_check(CheckSpec(check="equals", field="a"))
    out = CaseOutput(case_id="c1", trial=0, error="timeout")
    result = await check.score(_case(a=1), out)
    assert result.error is not None
    assert not result.passed


# ---- regex --------------------------------------------------------------


async def test_regex(run_check: ScoreFn) -> None:
    spec = {"check": "regex", "field": "bill_no", "pattern": r"^INV-\d+$"}
    assert (await run_check(spec, _case(), _out({"bill_no": "INV-42"}))).passed
    assert not (await run_check(spec, _case(), _out({"bill_no": "42"}))).passed
    whole = await run_check(
        {"check": "regex", "pattern": '"ok": ?true'}, _case(), _out({"ok": True})
    )
    assert whole.passed


def test_regex_bad_pattern_rejected() -> None:
    with pytest.raises(ValueError, match="pattern"):
        build_check(CheckSpec(check="regex", pattern="("))
    with pytest.raises(ValueError, match="pattern"):
        build_check(CheckSpec(check="regex"))


# ---- number_within ------------------------------------------------------


async def test_number_within_integer_paise(run_check: ScoreFn) -> None:
    spec = {"check": "number_within", "field": "total_paise", "tolerance": 100}
    case = _case(total_paise=123_456)
    assert (await run_check(spec, case, _out({"total_paise": 123_556}))).passed
    assert (await run_check(spec, case, _out({"total_paise": 123_356}))).passed
    off = await run_check(spec, case, _out({"total_paise": 123_557}))
    assert not off.passed
    assert off.score == 0.0


async def test_number_within_exact_by_default_and_decimal_strings(run_check: ScoreFn) -> None:
    spec = {"check": "number_within", "field": "total"}
    assert (await run_check(spec, _case(total="1,234.50"), _out({"total": 1234.5}))).passed
    assert not (await run_check(spec, _case(total=0.3), _out({"total": 0.1 + 0.2}))).passed
    tol = {"check": "number_within", "field": "total", "tolerance": "0.01"}
    assert (await run_check(tol, _case(total=0.3), _out({"total": 0.1 + 0.2}))).passed


async def test_number_within_non_number_scores_zero(run_check: ScoreFn) -> None:
    spec = {"check": "number_within", "field": "total"}
    result = await run_check(spec, _case(total=10), _out({"total": "ten"}))
    assert result.score == 0.0
    assert "number" in result.detail
    boolean = await run_check(spec, _case(total=1), _out({"total": True}))
    assert boolean.score == 0.0


def test_number_within_rejects_bad_tolerance() -> None:
    with pytest.raises(ValueError, match="tolerance"):
        build_check(CheckSpec(check="number_within", field="t", tolerance=-1))
    with pytest.raises(ValueError, match="tolerance"):
        build_check(CheckSpec(check="number_within", field="t", tolerance="abc"))


# ---- date_equals --------------------------------------------------------


async def test_date_equals_iso_and_formats(run_check: ScoreFn) -> None:
    spec = {"check": "date_equals", "field": "bill_date", "formats": ["%d/%m/%y", "%d-%m-%Y"]}
    case = _case(bill_date="2026-07-23")
    assert (await run_check(spec, case, _out({"bill_date": "23/07/26"}))).passed
    assert (await run_check(spec, case, _out({"bill_date": "23-07-2026"}))).passed
    assert (await run_check(spec, case, _out({"bill_date": "2026-07-23T10:00:00"}))).passed
    assert not (await run_check(spec, case, _out({"bill_date": "23/07/24"}))).passed


async def test_date_equals_unparseable_scores_zero(run_check: ScoreFn) -> None:
    spec = {"check": "date_equals", "field": "d"}
    result = await run_check(spec, _case(d="2026-07-23"), _out({"d": "23/07/26"}))
    assert result.score == 0.0
    assert "date" in result.detail


# ---- must_not_claim -----------------------------------------------------


async def test_must_not_claim(run_check: ScoreFn) -> None:
    spec = {"check": "must_not_claim", "patterns": ["ABCDE1234F", r"guarantee(d)?"]}
    clean = await run_check(spec, _case(), _out({"answer": 5}))
    leak = await run_check(spec, _case(), _out({"answer": 5, "note": "PAN ABCDE1234F"}))
    nested = await run_check(spec, _case(), _out(["we guaranteed it"]))
    assert clean.passed
    assert clean.score == 1.0
    assert not leak.passed
    assert "ABCDE1234F" in leak.detail
    assert not nested.passed


def test_must_not_claim_needs_patterns() -> None:
    with pytest.raises(ValueError, match="patterns"):
        build_check(CheckSpec(check="must_not_claim"))


async def test_must_not_claim_passes_when_field_absent(run_check: ScoreFn) -> None:
    spec = {"check": "must_not_claim", "field": "note", "patterns": ["ABCDE1234F"]}
    result = await run_check(spec, _case(), _out({"answer": 5}))
    assert result.passed
    assert result.score == 1.0
    assert "absent" in result.detail


async def test_positive_check_on_absent_field_still_scores_zero(run_check: ScoreFn) -> None:
    result = await run_check({"check": "regex", "field": "x", "pattern": "a"}, _case(), _out({}))
    assert result.score == 0.0
    assert "missing" in result.detail

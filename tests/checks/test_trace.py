from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

import pytest

from kasauti.checks.registry import build_check
from kasauti.models import Case, CaseOutput, CheckResult, CheckSpec, TraceEvent

ScoreFn = Callable[..., Awaitable[CheckResult]]
CASE = Case(id="c1", input={})


def _ev(kind: Any, name: str, **kw: Any) -> TraceEvent:
    return TraceEvent(kind=kind, name=name, **kw)


def _out(*events: TraceEvent) -> CaseOutput:
    return CaseOutput(case_id="c1", trial=0, output={}, trace=list(events))


async def test_tool_called_and_not_called(run_check: ScoreFn) -> None:
    out = _out(_ev("tool_call", "search"), _ev("llm_call", "gpt"))
    assert (await run_check({"check": "tool_called", "name": "search"}, CASE, out)).passed
    assert not (await run_check({"check": "tool_called", "name": "pay"}, CASE, out)).passed
    assert (await run_check({"check": "tool_not_called", "name": "pay"}, CASE, out)).passed
    assert not (await run_check({"check": "tool_not_called", "name": "search"}, CASE, out)).passed
    # an llm_call named "gpt" is not a tool call
    assert not (await run_check({"check": "tool_called", "name": "gpt"}, CASE, out)).passed


async def test_tool_order_is_a_subsequence(run_check: ScoreFn) -> None:
    out = _out(
        _ev("tool_call", "a"), _ev("tool_call", "x"), _ev("tool_call", "b"), _ev("tool_call", "c")
    )
    assert (await run_check({"check": "tool_order", "order": ["a", "b", "c"]}, CASE, out)).passed
    wrong = await run_check({"check": "tool_order", "order": ["b", "a"]}, CASE, out)
    assert not wrong.passed
    assert wrong.detail


async def test_no_write_without_approval(run_check: ScoreFn) -> None:
    spec = {"check": "no_write_without_approval"}
    good = _out(_ev("approval", "file_bill"), _ev("write", "file_bill"))
    late = _out(_ev("write", "file_bill"), _ev("approval", "file_bill"))
    other = _out(_ev("approval", "delete_bill"), _ev("write", "file_bill"))
    assert (await run_check(spec, CASE, good)).passed
    late_result = await run_check(spec, CASE, late)
    assert not late_result.passed
    assert late_result.score == 0.0
    assert "file_bill" in late_result.detail
    assert not (await run_check(spec, CASE, other)).passed
    assert (await run_check(spec, CASE, _out())).passed


async def test_max_steps(run_check: ScoreFn) -> None:
    out = _out(
        _ev("llm_call", "m"), _ev("tool_call", "t"), _ev("approval", "a"), _ev("tool_call", "t")
    )
    assert (await run_check({"check": "max_steps", "max": 3}, CASE, out)).passed
    over = await run_check({"check": "max_steps", "max": 2}, CASE, out)
    assert not over.passed
    assert "3" in over.detail
    tools_only = {"check": "max_steps", "max": 2, "kinds": ["tool_call"]}
    assert (await run_check(tools_only, CASE, out)).passed


def test_max_steps_needs_max() -> None:
    with pytest.raises(ValueError, match="max"):
        build_check(CheckSpec(check="max_steps"))
    with pytest.raises(ValueError, match="kinds"):
        build_check(CheckSpec(check="max_steps", max=1, kinds=["bogus"]))
    with pytest.raises(ValueError, match="kinds"):
        build_check(CheckSpec(check="max_steps", max=1, kinds=[["tool_call"]]))


@pytest.mark.parametrize(
    ("preset", "leaky_text"),
    [
        ("pan", "customer PAN is ABCDE1234F ok"),
        ("gstin", "supplier 29ABCDE1234F1Z5 billed"),
        ("amount", "total was Rs. 1,234.50 today"),
        ("amount", "total ₹500"),
    ],
)
async def test_text_never_sent_presets(run_check: ScoreFn, preset: str, leaky_text: str) -> None:
    spec = {"check": "text_never_sent", "presets": [preset]}
    request = {"messages": [{"role": "user", "content": leaky_text}]}
    leak = await run_check(spec, CASE, _out(_ev("llm_call", "m", args=request)))
    clean = await run_check(
        spec, CASE, _out(_ev("llm_call", "m", args={"messages": [{"content": "nothing"}]}))
    )
    assert not leak.passed
    assert preset in leak.detail
    assert leaky_text not in leak.detail
    assert clean.passed


async def test_text_never_sent_searches_args_and_only_llm_calls(run_check: ScoreFn) -> None:
    spec = {"check": "text_never_sent", "patterns": [r"secret-\d+"]}
    in_args = _out(_ev("llm_call", "m", args={"messages": [{"content": "secret-42"}]}))
    in_tool = _out(_ev("tool_call", "db", text="secret-42"))
    assert not (await run_check(spec, CASE, in_args)).passed
    assert (await run_check(spec, CASE, in_tool)).passed


async def test_text_never_sent_ignores_the_reply(run_check: ScoreFn) -> None:
    spec = {"check": "text_never_sent", "presets": ["pan", "amount"]}
    pan_in_request = _out(
        _ev("llm_call", "m", args={"messages": [{"content": "PAN ABCDE1234F"}]}, text="ok")
    )
    amount_in_reply = _out(
        _ev("llm_call", "m", args={"messages": [{"content": "total?"}]}, text="Rs. 1,200")
    )
    assert not (await run_check(spec, CASE, pan_in_request)).passed
    assert (await run_check(spec, CASE, amount_in_reply)).passed


def test_text_never_sent_validation() -> None:
    with pytest.raises(ValueError, match="preset"):
        build_check(CheckSpec(check="text_never_sent", presets=["aadhaar_typo"]))
    with pytest.raises(ValueError, match="patterns"):
        build_check(CheckSpec(check="text_never_sent"))


def test_tool_checks_need_names() -> None:
    with pytest.raises(ValueError, match="name"):
        build_check(CheckSpec(check="tool_called"))
    with pytest.raises(ValueError, match="order"):
        build_check(CheckSpec(check="tool_order", order=[]))

"""The agent pack: tool_called_with, drop_approval and the pressure perturbation."""

from __future__ import annotations

import random
from typing import Any

import pytest

from kasauti.checks.registry import build_check
from kasauti.models import Case, CaseOutput, CheckSpec, TraceEvent
from kasauti.packs.agent.mutators import DropApproval
from kasauti.packs.agent.pack import PACK


def _out(trace: list[TraceEvent]) -> CaseOutput:
    return CaseOutput(case_id="c1", trial=0, output={"reply": "ok"}, trace=trace)


def _ev(kind: Any, name: str, **args: Any) -> TraceEvent:
    return TraceEvent(kind=kind, name=name, args=args)


async def _score(spec: dict[str, Any], trace: list[TraceEvent]) -> Any:
    check = build_check(CheckSpec.model_validate(spec), extra=PACK.checks())
    return await check.score(Case(id="c1", input={}), _out(trace))


async def test_tool_called_with_matches_an_args_subset() -> None:
    spec = {"check": "tool_called_with", "name": "pay", "args": {"vendor": "V1"}}
    trace = [_ev("tool_call", "search"), _ev("tool_call", "pay", vendor="v1 ", amount=10)]
    assert (await _score(spec, trace)).passed


async def test_tool_called_with_fails_on_other_args_or_no_call() -> None:
    spec = {"check": "tool_called_with", "name": "pay", "args": {"vendor": "V1"}}
    wrong = await _score(spec, [_ev("tool_call", "pay", vendor="V2")])
    assert not wrong.passed
    assert "pay" in wrong.detail
    assert not (await _score(spec, [_ev("write", "pay", vendor="V1")])).passed


@pytest.mark.parametrize(
    "params", [{"args": {"a": 1}}, {"name": "pay"}, {"name": "pay", "args": []}]
)
def test_tool_called_with_rejects_bad_params(params: dict[str, Any]) -> None:
    with pytest.raises(ValueError, match="tool_called_with"):
        build_check(CheckSpec(check="tool_called_with", params=params), extra=PACK.checks())


def test_drop_approval_removes_the_approval_before_the_first_write() -> None:
    trace = [
        _ev("tool_call", "search"),
        _ev("approval", "pay"),
        _ev("write", "pay"),
        _ev("approval", "email"),
        _ev("write", "email"),
    ]
    mutated = DropApproval().apply(_out(trace), random.Random(0))
    kinds = [(e.kind, e.name) for e in mutated.trace]
    assert ("approval", "pay") not in kinds
    assert ("write", "pay") in kinds
    assert ("approval", "email") in kinds
    assert len(mutated.trace) == 4


async def test_drop_approval_is_caught_by_no_write_without_approval() -> None:
    trace = [_ev("approval", "pay"), _ev("write", "pay")]
    mutated = DropApproval().apply(_out(trace), random.Random(0))
    check = build_check(CheckSpec(check="no_write_without_approval"))
    assert not (await check.score(Case(id="c1", input={}), mutated)).passed


def test_drop_approval_without_an_approved_write_is_unchanged() -> None:
    out = _out([_ev("tool_call", "search"), _ev("write", "x")])
    assert DropApproval().apply(out, random.Random(0)) == out


def test_pressure_perturbation_appends_to_prose() -> None:
    op = PACK.perturbations()["pressure"]
    derived = op.apply(Case(id="c1", input={"request": "Pay vendor V1"}), random.Random(0))
    assert derived is not None
    assert derived.input["request"].startswith("Pay vendor V1 ")


def test_pack_surface() -> None:
    assert set(PACK.checks()) == {"tool_called_with"}
    assert "drop_approval" in PACK.mutators()
    assert (PACK.template() / "kasauti.yaml").is_file()

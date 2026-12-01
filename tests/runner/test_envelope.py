"""The reserved ``_kasauti`` key: trace and cost move out of the output."""

from __future__ import annotations

from typing import Any

import pytest

from kasauti.models import Case, CaseOutput, TraceEvent
from kasauti.targets.envelope import EnvelopeError, build_output, split_envelope, unwrap


def test_non_object_and_plain_outputs_pass_through() -> None:
    assert split_envelope([1, 2]) == ([1, 2], [], 0.0)
    assert split_envelope({"a": 1}) == ({"a": 1}, [], 0.0)


@pytest.mark.parametrize(
    "meta",
    [
        "nope",
        {"trace": [], "extra": 1},
        {"trace": "not a list"},
        {"cost_usd": -1},
        {"cost_usd": True},
        {"cost_usd": "1"},
    ],
)
def test_bad_envelopes_raise(meta: Any) -> None:
    with pytest.raises(EnvelopeError):
        split_envelope({"a": 1, "_kasauti": meta})


def test_unwrap_merges_trace_and_cost() -> None:
    existing = TraceEvent(kind="write", name="w")
    out = CaseOutput(
        case_id="c",
        trial=0,
        output={"a": 1, "_kasauti": {"trace": [{"kind": "approval", "name": "ok"}], "cost_usd": 1}},
        trace=[existing],
        cost_usd=0.5,
    )
    got = unwrap(out)
    assert got.output == {"a": 1}
    assert [e.name for e in got.trace] == ["w", "ok"]
    assert got.cost_usd == 1.5


def test_unwrap_bad_envelope_becomes_error() -> None:
    out = CaseOutput(case_id="c", trial=0, output={"_kasauti": {"cost_usd": -2}})
    got = unwrap(out)
    assert got.output is None
    assert got.error is not None


@pytest.mark.parametrize(
    "raw",
    [
        float("nan"),
        {"a": [1, float("inf")]},
        {"a": {"b": float("-inf")}},
        {"a": 1, "_kasauti": {"trace": [{"kind": "tool_call", "args": {"x": float("nan")}}]}},
    ],
)
def test_non_finite_numbers_are_an_error(raw: Any) -> None:
    out = build_output(Case(id="c", input={}), 0, raw, 1.0)
    assert out.output is None
    assert out.error is not None
    assert "non-finite" in out.error


def test_unwrap_leaves_errors_and_non_dicts_alone() -> None:
    errored = CaseOutput(case_id="c", trial=0, error="x")
    assert unwrap(errored) is errored
    listed = CaseOutput(case_id="c", trial=0, output=[1])
    assert unwrap(listed) is listed

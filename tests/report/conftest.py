"""Hand-built comparisons for the three fixture stories.

The compare and gate modules are built in parallel, so these fixtures spell out
the ``Comparison`` and ``Verdict`` each recorded run pair should produce.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import pytest

from kasauti.models import (
    EXIT_ERROR,
    EXIT_FAIL,
    EXIT_OK,
    Comparison,
    MetricDelta,
    RunManifest,
    Verdict,
)

RUNS = Path(__file__).resolve().parents[2] / "fixtures" / "runs"
GOLDEN = Path(__file__).resolve().parent / "golden"

FLIPPED_REGRESSED = ["t011", "t024", "t027", "t031", "t032", "t033", "t038", "t039"]
FLIPPED_ERRORS = ["t002", "t010", "t018"]


@dataclass(frozen=True)
class Story:
    name: str
    cmp: Comparison
    verdict: Verdict
    manifests: dict[str, RunManifest]


def load_manifest(run: str) -> RunManifest:
    with (RUNS / f"{run}.json").open(encoding="utf-8") as handle:
        return RunManifest.model_validate(json.load(handle)["manifest"])


def _latency(p_worse: float = 0.5) -> MetricDelta:
    return MetricDelta(
        metric="latency_ms",
        kind="graded",
        base=12.0,
        head=12.0,
        delta=0.0,
        low=0.0,
        high=0.0,
        p_worse=p_worse,
        n=40,
    )


def story_pass() -> Story:
    answer = MetricDelta(
        metric="answer",
        kind="binary",
        base=1.0,
        head=1.0,
        delta=0.0,
        low=-0.045,
        high=0.045,
        p_worse=0.5,
        n=40,
        detectable_drop=0.075,
    )
    return Story(
        name="pass",
        cmp=Comparison(deltas=[answer, _latency()]),
        verdict=Verdict(status="pass", reasons=["no gated metric dropped"], exit_code=EXIT_OK),
        manifests={"base": load_manifest("base"), "head": load_manifest("base")},
    )


def story_fail() -> Story:
    answer = MetricDelta(
        metric="answer",
        kind="binary",
        base=1.0,
        head=0.8,
        delta=-0.2,
        low=-0.331,
        high=-0.094,
        p_worse=0.9999,
        n=40,
        detectable_drop=0.075,
        flipped_to_fail=FLIPPED_REGRESSED,
    )
    return Story(
        name="fail",
        cmp=Comparison(deltas=[answer, _latency()]),
        verdict=Verdict(
            status="fail",
            reasons=["answer: dropped 0.200 (max_drop 0.020) with P(worse) 100.0%"],
            exit_code=EXIT_FAIL,
        ),
        manifests={"base": load_manifest("base"), "head": load_manifest("head_regressed")},
    )


def story_error() -> Story:
    answer = MetricDelta(
        metric="answer",
        kind="binary",
        base=1.0,
        head=0.914,
        delta=-0.086,
        low=-0.19,
        high=-0.01,
        p_worse=0.985,
        n=35,
        detectable_drop=0.083,
        flipped_to_fail=FLIPPED_ERRORS,
    )
    return Story(
        name="error",
        cmp=Comparison(
            deltas=[answer, _latency()],
            error_rate=5 / 42,
            notes=["5 head outputs errored and were left out of the metrics"],
        ),
        verdict=Verdict(
            status="error",
            reasons=["error rate 11.9% is above max_error_rate 5.0%"],
            exit_code=EXIT_ERROR,
        ),
        manifests={"base": load_manifest("base"), "head": load_manifest("head_errors")},
    )


STORIES = {"pass": story_pass, "fail": story_fail, "error": story_error}


@pytest.fixture(params=sorted(STORIES))
def story(request: pytest.FixtureRequest) -> Story:
    return STORIES[request.param]()


@pytest.fixture
def pass_story() -> Story:
    return story_pass()


@pytest.fixture
def fail_story() -> Story:
    return story_fail()


@pytest.fixture
def error_story() -> Story:
    return story_error()

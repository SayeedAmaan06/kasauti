"""Small builders for synthetic runs and comparisons used by the gate tests."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from kasauti.models import (
    CaseOutput,
    CaseScore,
    CheckResult,
    Comparison,
    MetricDelta,
    RunManifest,
    RunResult,
    Tier,
)

RUNS = Path(__file__).resolve().parents[2] / "fixtures" / "runs"
STARTED = datetime(2026, 12, 1, 6, 0, 0, tzinfo=UTC)


def load_fixture(name: str) -> RunResult:
    text = (RUNS / f"{name}.json").read_text(encoding="utf-8")
    return RunResult.model_validate_json(text)


def result(
    metric: str,
    score: float,
    *,
    check: str | None = None,
    passed: bool | None = None,
    error: str | None = None,
) -> CheckResult:
    return CheckResult(
        check=check or metric,
        metric=metric,
        score=score,
        passed=score >= 1.0 if passed is None else passed,
        error=error,
    )


@dataclass(frozen=True)
class Entry:
    """One case-trial: its output fields and its check results."""

    case_id: str
    trial: int = 0
    tier: Tier = "quality"
    results: tuple[CheckResult, ...] = ()
    error: str | None = None
    latency_ms: float = 10.0
    cost_usd: float = 0.0
    output: Any = field(default_factory=lambda: {"answer": 1})


def run_of(
    entries: Iterable[Entry],
    *,
    trials: int = 1,
    clusters: Mapping[str, str] | None = None,
    **manifest: Any,
) -> RunResult:
    rows = list(entries)
    outputs = [
        CaseOutput(
            case_id=e.case_id,
            trial=e.trial,
            output=None if e.error else e.output,
            error=e.error,
            latency_ms=e.latency_ms,
            cost_usd=e.cost_usd,
        )
        for e in rows
    ]
    scores = [
        CaseScore(
            case_id=e.case_id,
            trial=e.trial,
            tier=e.tier,
            results=[] if e.error else list(e.results),
        )
        for e in rows
    ]
    fields: dict[str, Any] = {
        "suite": "s",
        "split": "dev",
        "git_sha": "0" * 40,
        "cases_hash": "h",
        "target_fingerprint": "f",
        "kasauti_version": "0.1.0",
        "seed": 0,
        "started_at": STARTED,
        "trials": trials,
        **manifest,
    }
    return RunResult(
        manifest=RunManifest(**fields),
        outputs=outputs,
        scores=scores,
        clusters=dict(clusters or {}),
    )


def scored_run(values: Mapping[str, float], metric: str = "answer", **kwargs: Any) -> RunResult:
    """One trial per case, one quality result per case with the given score."""
    return run_of(
        (Entry(case_id=cid, results=(result(metric, v),)) for cid, v in values.items()),
        **kwargs,
    )


def passes(prefix: str, count: int, *, failing: Iterable[int] = ()) -> dict[str, float]:
    """``count`` binary cases named ``<prefix><i>``; those in ``failing`` score 0."""
    bad = set(failing)
    return {f"{prefix}{i:03d}": 0.0 if i in bad else 1.0 for i in range(count)}


def delta(
    metric: str,
    *,
    base: float = 0.9,
    head: float = 0.9,
    change: float = 0.0,
    p_worse: float = 0.5,
    n: int = 100,
    skipped_reason: str | None = None,
) -> MetricDelta:
    return MetricDelta(
        metric=metric,
        kind="binary",
        base=base,
        head=head,
        delta=change,
        low=change - 0.05,
        high=change + 0.05,
        p_worse=p_worse,
        n=n,
        skipped_reason=skipped_reason,
    )


def comparison(*deltas: MetricDelta, **kwargs: Any) -> Comparison:
    return Comparison(deltas=list(deltas), **kwargs)

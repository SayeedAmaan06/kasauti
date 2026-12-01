"""``compare`` groups each run's quality results once, not once per metric and helper."""

from __future__ import annotations

from collections import Counter

import pytest
from gate_builders import Entry, result, run_of

from kasauti import aggregate, run_index
from kasauti.compare import compare
from kasauti.models import GateSpec, MetricGate, RunResult

METRICS = ("a", "b", "c", "d")


def _run(seed: int, trials: int = 2) -> RunResult:
    entries = [
        Entry(
            case_id=f"c{c}",
            trial=t,
            results=tuple(
                result(m, float((c + t + seed + i) % 3 != 0)) for i, m in enumerate(METRICS)
            ),
        )
        for c in range(25)
        for t in range(trials)
    ]
    return run_of(entries, trials=trials)


def _count_builds(monkeypatch: pytest.MonkeyPatch) -> Counter[int]:
    built: Counter[int] = Counter()
    real = run_index.build_index

    def counting(run: RunResult) -> run_index.RunIndex:
        built[id(run)] += 1
        return real(run)

    monkeypatch.setattr(run_index, "build_index", counting)
    return built


def test_compare_builds_each_runs_grouping_once(monkeypatch: pytest.MonkeyPatch) -> None:
    base, head = _run(0), _run(1)
    gate = GateSpec(metrics={m: MetricGate(max_drop=0.05) for m in METRICS})
    built = _count_builds(monkeypatch)

    compare(base, head, gate)

    assert built == Counter({id(base): 1, id(head): 1})


def test_compare_with_no_base_builds_head_once(monkeypatch: pytest.MonkeyPatch) -> None:
    head = _run(1)
    built = _count_builds(monkeypatch)

    compare(None, head, GateSpec())

    assert built[id(head)] == 1
    assert sum(built.values()) == 2  # head, and the empty stand-in for base


def test_an_index_gives_the_same_values_as_the_single_call_helpers() -> None:
    run = _run(2)
    index = run_index.build_index(run)
    assert aggregate.quality_metrics(run) == index.metrics == frozenset(METRICS)
    for metric in METRICS:
        for judge in (False, True):
            assert aggregate.metric_case_values(run, metric, judge=judge) == index.case_values(
                metric, judge=judge
            )
        assert aggregate.trial_outcomes(run, metric, 2) == index.trial_outcomes(metric, 2)
        assert aggregate.reliability(run, metric, 2) == index.reliability(metric, 2)
        assert aggregate.reliability_excluded(run, metric, 2) == 0
    assert index.results("missing") == ()

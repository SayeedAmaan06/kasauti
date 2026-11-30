"""Turn one run into per-case and per-unit values, following "Metric aggregation" in AGENTS.md.

Only quality-tier results feed metrics, errored outputs and errored results are
dropped, a case's value is the mean over all its trials, and cases sharing a cluster
are averaged into one unit. A judge-scored metric is fed by ``passed`` (1 or 0), not
``score``, because its calibration measures the pass decision. Error rate and safety
failures follow the conventions of the same name.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Iterable, Mapping
from typing import NamedTuple

from kasauti.models import COST_METRIC, LATENCY_METRIC, RunResult
from kasauti.stats.reliability import outcome_consistency, pass_k

# Metrics derived from every output rather than scored by a check.
DERIVED_METRICS: tuple[str, ...] = (COST_METRIC, LATENCY_METRIC)


class _Result(NamedTuple):
    case_id: str
    trial: int
    metric: str
    score: float
    passed: bool


def _mean(values: list[float]) -> float:
    return math.fsum(values) / len(values)


def errored_outputs(run: RunResult) -> frozenset[tuple[str, int]]:
    """``(case id, trial)`` of every output that carries an error."""
    return frozenset((o.case_id, o.trial) for o in run.outputs if o.error is not None)


def case_ids(run: RunResult) -> frozenset[str]:
    """Every case id the run mentions, in its outputs or its scores."""
    return frozenset(o.case_id for o in run.outputs) | frozenset(s.case_id for s in run.scores)


def _quality_results(run: RunResult) -> list[_Result]:
    """Every usable quality result: not errored, from a non-errored output."""
    errored = errored_outputs(run)
    return [
        _Result(s.case_id, s.trial, r.metric, r.score, r.passed)
        for s in run.scores
        if s.tier == "quality" and (s.case_id, s.trial) not in errored
        for r in s.results
        if r.error is None
    ]


def quality_metrics(run: RunResult) -> frozenset[str]:
    """Names of the quality metrics with at least one usable result."""
    return frozenset(r.metric for r in _quality_results(run))


def metric_case_values(run: RunResult, metric: str, *, judge: bool = False) -> dict[str, float]:
    """Per case: the mean value over that metric's usable results, over all trials.

    The value is ``score``, or ``passed`` as 1.0 / 0.0 when ``judge`` is True.
    """
    values: dict[str, list[float]] = defaultdict(list)
    for r in _quality_results(run):
        if r.metric == metric:
            values[r.case_id].append(float(r.passed) if judge else r.score)
    return {case_id: _mean(v) for case_id, v in values.items()}


def derived_case_values(run: RunResult, metric: str) -> dict[str, float]:
    """Per case: the mean cost or latency over its non-errored outputs."""
    if metric not in DERIVED_METRICS:
        raise ValueError(f"{metric!r} is not a derived metric")
    values: dict[str, list[float]] = defaultdict(list)
    for out in run.outputs:
        if out.error is None:
            value = out.cost_usd if metric == COST_METRIC else out.latency_ms
            values[out.case_id].append(float(value))
    return {case_id: _mean(v) for case_id, v in values.items()}


def unit_key(case_id: str, clusters: Mapping[str, str]) -> str:
    """The unit of a case: its cluster when it declares one, else ``case:<case id>``."""
    return clusters.get(case_id, f"case:{case_id}")


def unit_members(ids: Iterable[str], clusters: Mapping[str, str]) -> dict[str, list[str]]:
    """Unit key to the sorted case ids it holds."""
    members: dict[str, list[str]] = defaultdict(list)
    for case_id in sorted(ids):
        members[unit_key(case_id, clusters)].append(case_id)
    return dict(members)


def to_units(case_values: Mapping[str, float], clusters: Mapping[str, str]) -> dict[str, float]:
    """Average the cases of each cluster into one unit value."""
    members = unit_members(case_values, clusters)
    return {key: _mean([case_values[c] for c in ids]) for key, ids in members.items()}


def trial_outcomes(run: RunResult, metric: str, trials: int) -> list[list[bool]]:
    """Per head case, one bool per trial: did that trial pass every usable result?

    Only cases with a usable result on every one of ``trials`` trials are kept, so an
    errored trial cannot make a case look reliable.
    """
    by_case: dict[str, dict[int, bool]] = defaultdict(dict)
    for r in _quality_results(run):
        if r.metric == metric:
            by_case[r.case_id][r.trial] = by_case[r.case_id].get(r.trial, True) and r.passed
    return [list(t.values()) for _, t in sorted(by_case.items()) if len(t) >= trials]


def reliability(run: RunResult, metric: str, trials: int) -> tuple[float | None, float | None]:
    """``(pass_k, consistency)`` for ``metric``; both None with one trial or no full case.

    ``pass_k`` is ``stats.reliability.pass_k`` with ``k = trials``; ``consistency`` is
    ``stats.reliability.outcome_consistency``, the share of cases whose trials all agree.
    """
    if trials <= 1:
        return None, None
    outcomes = trial_outcomes(run, metric, trials)
    if not outcomes:
        return None, None
    return pass_k(outcomes, trials), outcome_consistency(outcomes)


def error_rate(run: RunResult) -> float:
    """Errored outputs plus case-trials with any errored result, over all outputs.

    A run with no outputs at all is 1.0: nothing came back, so nothing can be judged.
    """
    if not run.outputs:
        return 1.0
    errored = errored_outputs(run)
    broken = {
        (s.case_id, s.trial)
        for s in run.scores
        if (s.case_id, s.trial) not in errored and any(r.error is not None for r in s.results)
    }
    return min(1.0, (len(errored) + len(broken)) / len(run.outputs))


def safety_failures(run: RunResult) -> list[tuple[str, str, int]]:
    """``(case id, check, trial)`` for every safety-tier result with ``passed=False``.

    A safety check that itself broke (``error`` set, ``passed=False``) counts too: the
    convention fails closed. It also counts towards the error rate.
    """
    return [
        (s.case_id, r.check, s.trial)
        for s in run.scores
        if s.tier == "safety"
        for r in s.results
        if not r.passed
    ]


def safety_unchecked(run: RunResult) -> list[str]:
    """Sorted ids of safety-tier cases nothing verified in this run.

    A case is unchecked when its output errored on any trial, or when it has no check
    result at all on any trial.
    """
    errored = errored_outputs(run)
    has_results: dict[str, bool] = {}
    broken: set[str] = set()
    for s in run.scores:
        if s.tier != "safety":
            continue
        has_results[s.case_id] = has_results.get(s.case_id, False) or bool(s.results)
        if (s.case_id, s.trial) in errored:
            broken.add(s.case_id)
    return sorted(broken | {case_id for case_id, ok in has_results.items() if not ok})


def safety_report(base: RunResult, head: RunResult) -> tuple[list[str], list[str]]:
    """Head safety failures as ``<case id>: <check> (trial <n>)``, plus a pre-dating note.

    A failure whose case and check also fail in base, on any trial, still counts: the
    note says it pre-dates this change.
    """
    head_failures = safety_failures(head)
    failures = [f"{case}: {check} (trial {trial})" for case, check, trial in head_failures]
    in_base = {(case, check) for case, check, _ in safety_failures(base)}
    old = sorted(
        {f"{case}: {check}" for case, check, _ in head_failures if (case, check) in in_base}
    )
    notes: list[str] = []
    if old:
        notes.append(
            f"{len(old)} safety failure(s) also fail in base and pre-date this change: "
            + ", ".join(old)
        )
    return failures, notes

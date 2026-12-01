"""One run's usable quality results, grouped by metric once and read many times.

``build_index(run)`` applies the first rules of "Metric aggregation" in AGENTS.md:
only quality-tier results, none with ``error`` set, none from an errored output.
``kasauti.compare`` builds one ``RunIndex`` per run at the start of a comparison and
reads every metric from it; the single-call helpers in ``kasauti.aggregate`` build a
fresh one each time.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import NamedTuple

from kasauti.models import CaseScore, RunResult
from kasauti.stats.reliability import outcome_consistency, pass_k


class QualityResult(NamedTuple):
    case_id: str
    trial: int
    metric: str
    score: float
    passed: bool


def mean(values: list[float]) -> float:
    return math.fsum(values) / len(values)


def errored_outputs(run: RunResult) -> frozenset[tuple[str, int]]:
    """``(case id, trial)`` of every output that carries an error."""
    return frozenset((o.case_id, o.trial) for o in run.outputs if o.error is not None)


def usable_results(
    scores: Iterable[CaseScore], errored: Collection[tuple[str, int]] = frozenset()
) -> list[QualityResult]:
    """Every usable quality result: not errored, from a case-trial not in ``errored``."""
    return [
        QualityResult(s.case_id, s.trial, r.metric, r.score, r.passed)
        for s in scores
        if s.tier == "quality" and (s.case_id, s.trial) not in errored
        for r in s.results
        if r.error is None
    ]


def case_means(results: Iterable[QualityResult], metric: str, judge: bool) -> dict[str, float]:
    """Per case: the mean of ``metric``'s values (``passed`` for a judge metric)."""
    values: dict[str, list[float]] = defaultdict(list)
    for r in results:
        if r.metric == metric:
            values[r.case_id].append(float(r.passed) if judge else r.score)
    return {case_id: mean(v) for case_id, v in values.items()}


@dataclass(frozen=True)
class RunIndex:
    """A run's usable quality results by metric, in their original order."""

    by_metric: Mapping[str, tuple[QualityResult, ...]]

    @property
    def metrics(self) -> frozenset[str]:
        return frozenset(self.by_metric)

    def results(self, metric: str) -> tuple[QualityResult, ...]:
        return self.by_metric.get(metric, ())

    def case_values(self, metric: str, *, judge: bool = False) -> dict[str, float]:
        """Per case: the mean value over ``metric``'s usable results, over all trials."""
        return case_means(self.results(metric), metric, judge)

    def trial_outcomes(self, metric: str, trials: int) -> list[list[bool]]:
        """Per case with a usable result on every trial: did each trial pass them all?"""
        by_case: dict[str, dict[int, bool]] = defaultdict(dict)
        for r in self.results(metric):
            by_case[r.case_id][r.trial] = by_case[r.case_id].get(r.trial, True) and r.passed
        return [list(t.values()) for _, t in sorted(by_case.items()) if len(t) >= trials]

    def reliability(self, metric: str, trials: int) -> tuple[float | None, float | None]:
        """``(pass_k, consistency)``; both None with one trial or no full case."""
        if trials <= 1:
            return None, None
        outcomes = self.trial_outcomes(metric, trials)
        if not outcomes:
            return None, None
        return pass_k(outcomes, trials), outcome_consistency(outcomes)

    def reliability_excluded(self, metric: str, trials: int) -> int:
        """Cases with a usable ``metric`` result on some trials but not on all."""
        if trials <= 1:
            return 0
        seen: dict[str, set[int]] = defaultdict(set)
        for r in self.results(metric):
            seen[r.case_id].add(r.trial)
        return sum(1 for t in seen.values() if len(t) < trials)


def build_index(run: RunResult) -> RunIndex:
    """Group ``run``'s usable quality results by metric, in one pass."""
    grouped: dict[str, list[QualityResult]] = defaultdict(list)
    for r in usable_results(run.scores, errored_outputs(run)):
        grouped[r.metric].append(r)
    return RunIndex(by_metric=MappingProxyType({m: tuple(rs) for m, rs in grouped.items()}))

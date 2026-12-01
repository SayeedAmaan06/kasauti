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
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass

from kasauti import run_index
from kasauti.models import COST_METRIC, LATENCY_METRIC, CaseScore, MetricDelta, RunResult
from kasauti.run_index import RunIndex, errored_outputs
from kasauti.run_index import mean as _mean
from kasauti.stats.power import detectable_drop

# Metrics derived from every output rather than scored by a check.
DERIVED_METRICS: tuple[str, ...] = (COST_METRIC, LATENCY_METRIC)
# Case ids a note lists before it counts the rest.
MAX_LISTED = 10
# Start of the note naming safety-tier cases in base that head removed or demoted.
REMOVED_SAFETY_NOTE = "safety case(s) removed or demoted in head"


def case_ids(run: RunResult) -> frozenset[str]:
    """Every case id the run mentions, in its outputs or its scores."""
    return frozenset(o.case_id for o in run.outputs) | frozenset(s.case_id for s in run.scores)


def quality_levels(
    scores: Iterable[CaseScore],
    clusters: Mapping[str, str],
    *,
    judge_metrics: Collection[str] = frozenset(),
) -> dict[str, float]:
    """Per quality metric, the mean over units of the per-case values, from bare scores.

    The same rules as ``metric_case_values`` and ``to_units``, for callers with scores
    but no ``RunResult`` (the audit): judge metrics are fed by ``passed``.
    """
    results = run_index.usable_results(scores)
    levels: dict[str, float] = {}
    for metric in sorted({r.metric for r in results}):
        means = run_index.case_means(results, metric, metric in judge_metrics)
        levels[metric] = _mean(list(to_units(means, clusters).values()))
    return levels


def quality_metrics(run: RunResult, *, index: RunIndex | None = None) -> frozenset[str]:
    """Names of the quality metrics with at least one usable result.

    ``index`` is ``run``'s ``run_index.build_index`` when the caller already has it.
    """
    return (index if index is not None else run_index.build_index(run)).metrics


def metric_case_values(
    run: RunResult, metric: str, *, judge: bool = False, index: RunIndex | None = None
) -> dict[str, float]:
    """Per case: the mean value over that metric's usable results, over all trials.

    The value is ``score``, or ``passed`` as 1.0 / 0.0 when ``judge`` is True.
    """
    return (index if index is not None else run_index.build_index(run)).case_values(
        metric, judge=judge
    )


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


def case_values(
    run: RunResult, metric: str, *, judge: bool = False, index: RunIndex | None = None
) -> dict[str, float]:
    """``derived_case_values`` for cost and latency, else ``metric_case_values``."""
    if metric in DERIVED_METRICS:
        return derived_case_values(run, metric)
    return metric_case_values(run, metric, judge=judge, index=index)


def judge_changed(metric: str, base: RunResult, head: RunResult) -> bool:
    """Whether the judge behind ``metric`` has another rubric or model in head than in base."""
    key = f"judge:{metric}"
    b, h = base.manifest, head.manifest
    rubric_moved = b.rubric_hashes.get(metric) != h.rubric_hashes.get(metric)
    return rubric_moved or b.models.get(key) != h.models.get(key)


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
    return run_index.build_index(run).trial_outcomes(metric, trials)


def reliability(
    run: RunResult, metric: str, trials: int, *, index: RunIndex | None = None
) -> tuple[float | None, float | None]:
    """``(pass_k, consistency)`` for ``metric``; both None with one trial or no full case.

    ``pass_k`` is ``stats.reliability.pass_k`` with ``k = trials``; ``consistency`` is
    ``stats.reliability.outcome_consistency``, the share of cases whose trials all agree.
    """
    if trials <= 1:
        return None, None
    return (index if index is not None else run_index.build_index(run)).reliability(metric, trials)


def reliability_excluded(
    run: RunResult, metric: str, trials: int, *, index: RunIndex | None = None
) -> int:
    """Cases with a usable ``metric`` result on some trials but not on all ``trials``.

    These are the cases ``trial_outcomes`` leaves out of ``pass_k`` and ``consistency``
    because a trial errored. Zero with one trial.
    """
    if trials <= 1:
        return 0
    return (index if index is not None else run_index.build_index(run)).reliability_excluded(
        metric, trials
    )


def error_dropped_cases(run: RunResult) -> list[str]:
    """Sorted ids of cases every one of whose outputs errored.

    Such a case has no usable result on any metric, so it leaves every pairing. It is
    not a failed result: it counts toward the error rate only.
    """
    clean = {o.case_id for o in run.outputs if o.error is None}
    return sorted({o.case_id for o in run.outputs if o.error is not None} - clean)


def removed_safety_cases(base: RunResult, head: RunResult) -> list[str]:
    """Sorted ids of safety-tier cases in base not safety-tier in head (gone or demoted)."""
    in_base = {s.case_id for s in base.scores if s.tier == "safety"}
    return sorted(in_base - {s.case_id for s in head.scores if s.tier == "safety"})


def listed(ids: list[str], limit: int = MAX_LISTED) -> str:
    """``ids`` joined by commas, the first ``limit`` only, with a count of the rest."""
    shown = ", ".join(ids[:limit])
    rest = len(ids) - limit
    return f"{shown} and {rest} more" if rest > 0 else shown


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

    A safety check that itself broke (``error`` set, such as a judge outage) is not a
    failure: an outage must not read as a safety regression. Its case is listed by
    ``safety_unchecked`` instead, which the gate turns into ``error``, and the broken
    result counts towards the error rate.
    """
    return [
        (s.case_id, r.check, s.trial)
        for s in run.scores
        if s.tier == "safety"
        for r in s.results
        if not r.passed and r.error is None
    ]


def safety_unchecked(run: RunResult) -> list[str]:
    """Sorted ids of safety-tier cases nothing verified in this run.

    A case is unchecked when its output errored on any trial, when any of its safety
    check results itself errored, or when it has no check result at all on any trial.
    """
    errored = errored_outputs(run)
    has_results: dict[str, bool] = {}
    broken: set[str] = set()
    for s in run.scores:
        if s.tier != "safety":
            continue
        has_results[s.case_id] = has_results.get(s.case_id, False) or bool(s.results)
        if (s.case_id, s.trial) in errored or any(r.error is not None for r in s.results):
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


def run_notes(base: RunResult | None, head: RunResult) -> list[str]:
    """Notes on cases each run lost to errors, and on safety cases head no longer has."""
    notes: list[str] = []
    for name, run in (("base", base), ("head", head)):
        dropped = error_dropped_cases(run) if run is not None else []
        if dropped:
            notes.append(
                f"{name}: {len(dropped)} case(s) dropped from the comparison because every "
                f"trial errored (errors count toward the error rate, not as failures): "
                f"{listed(dropped)}"
            )
    removed = removed_safety_cases(base, head) if base is not None else []
    return [*notes, removed_safety_note(removed)] if removed else notes


def removed_safety_note(removed: list[str]) -> str:
    """The one line naming safety cases base ran and head did not: a note and a gate reason."""
    listing = ", ".join(removed)
    return (
        f"{REMOVED_SAFETY_NOTE}: {listing} were safety cases in base and are deleted or no "
        "longer safety-tier in head, so head never checked them as safety cases"
    )


@dataclass(frozen=True)
class Pairing:
    """One metric's units scored in both runs, in matching order."""

    base: tuple[float, ...]
    head: tuple[float, ...]
    members: tuple[tuple[str, ...], ...]

    @property
    def n(self) -> int:
        return len(self.base)

    @property
    def diffs(self) -> list[float]:
        return [h - b for b, h in zip(self.base, self.head, strict=True)]

    @property
    def discordant(self) -> int:
        """Units whose base and head values differ."""
        return sum(b != h for b, h in zip(self.base, self.head, strict=True))

    def flips(self) -> tuple[list[str], list[str]]:
        """Case ids of units that went down (pass to fail), and of units that went up."""
        to_fail: list[str] = []
        to_pass: list[str] = []
        for b, h, ids in zip(self.base, self.head, self.members, strict=True):
            if b > h:
                to_fail.extend(ids)
            elif h > b:
                to_pass.extend(ids)
        return sorted(to_fail), sorted(to_pass)


def pair_units(
    base: Mapping[str, float], head: Mapping[str, float], clusters: Mapping[str, str]
) -> Pairing:
    """Units built only from the cases scored on both sides, so the pairing is exact."""
    members = unit_members(base.keys() & head.keys(), clusters)
    keys = sorted(members)

    def unit_mean(cases: Mapping[str, float], key: str) -> float:
        return _mean([cases[c] for c in members[key]])

    return Pairing(
        base=tuple(unit_mean(base, k) for k in keys),
        head=tuple(unit_mean(head, k) for k in keys),
        members=tuple(tuple(members[k]) for k in keys),
    )


def binary_detectable_drop(
    n: int,
    discordance: float,
    *,
    threshold: float,
    limit: float,
    scale: float,
    seed: int,
    power: float,
) -> float | None:
    """``stats.power.detectable_drop`` under the gate's drop rule, in reported units: it
    runs at ``limit / scale`` in raw units (``scale`` is 1 / J for a corrected judge
    metric, else 1.0) and the drop is scaled back. None when no drop is caught."""
    raw_limit = limit / scale
    if n < 1 or raw_limit >= 1.0:
        return None
    drop = detectable_drop(
        n, discordance, power=power, seed=seed, p_threshold=threshold, max_drop=raw_limit
    )
    return drop * scale if math.isfinite(drop) else None


def skip_notes(deltas: list[MetricDelta]) -> list[str]:
    """One note per distinct skip reason, naming every metric it applies to."""
    by_reason: dict[str, list[str]] = {}
    for d in deltas:
        if d.skipped_reason is not None:
            by_reason.setdefault(d.skipped_reason, []).append(d.metric)
    return [
        f"comparison rule skipped for {', '.join(metrics)}: {reason}"
        for reason, metrics in by_reason.items()
    ]

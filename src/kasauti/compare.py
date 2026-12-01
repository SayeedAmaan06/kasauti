"""Compare a head run with a base run, metric by metric, on the units both share.

Aggregation follows "Metric aggregation" in AGENTS.md; the per-run reductions live in
``kasauti.aggregate``. Binary metrics use the paired Dirichlet comparison and graded
metrics the paired comparison from ``kasauti.stats.paired``. ``delta`` is always the
raw paired difference on shared units, head minus base; ``low`` and ``high`` are the
posterior (binary) or t (graded) interval, and ``p_worse`` the evidence that head is
worse, read from the lower tail for ordinary metrics and the upper tail for
``cost_usd`` and ``latency_ms``.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass

from kasauti import aggregate
from kasauti.judge.calibration import corrected, judge_can_block
from kasauti.models import (
    LOWER_IS_BETTER,
    Calibration,
    Comparison,
    GateSpec,
    MetricDelta,
    MetricKind,
    RunManifest,
    RunResult,
)
from kasauti.stats.correction import corrected_change, youden
from kasauti.stats.paired import Paired, paired_change
from kasauti.stats.power import diffs_detectable_drop, observed_detectable_drop

# The detectable drop is the smallest true drop caught this often.
DETECT_POWER = 0.8
# Interval level used for the calibration widening, matching the paired_* defaults.
LEVEL = 0.95
# The skipped_reason of every metric when there is no base run to compare against.
NO_BASE_REASON = "no base run"
# Start of the note naming safety-tier cases present in base and absent from head.
REMOVED_SAFETY_NOTE = aggregate.REMOVED_SAFETY_NOTE


@dataclass(frozen=True)
class _Side:
    """One metric's values on one run: per case and per unit."""

    cases: Mapping[str, float]
    units: Mapping[str, float]

    @property
    def level(self) -> float:
        return math.fsum(self.units.values()) / len(self.units) if self.units else 0.0


@dataclass(frozen=True)
class _Pairing:
    """The shared units of one metric, in matching order."""

    base: tuple[float, ...]
    head: tuple[float, ...]
    members: tuple[tuple[str, ...], ...]

    @property
    def n(self) -> int:
        return len(self.base)

    @property
    def diffs(self) -> list[float]:
        return [h - b for b, h in zip(self.base, self.head, strict=True)]


@dataclass(frozen=True)
class _Context:
    clusters: Mapping[str, str]
    gate: GateSpec
    # Gated tolerance per metric (max_drop, or max_rise for cost and latency), at least 0.
    limits: Mapping[str, float]


@dataclass(frozen=True)
class _Draft:
    """A metric's delta before its detectable drop, which needs the whole family."""

    delta: MetricDelta
    kind: MetricKind
    pairing: _Pairing
    # Factor the judge correction applied to the change (1 / J), else 1.0.
    scale: float


def compare(base: RunResult | None, head: RunResult, gate: GateSpec) -> Comparison:
    """Compare ``head`` against ``base`` under the aggregation conventions.

    ``base`` and ``head`` levels are means over each run's own units, so the head
    floor covers added cases too; ``delta`` (raw, head minus base), its interval and
    ``p_worse`` come from the paired comparison over shared units only. Clusters come
    from the head run's map, falling back to base. Judge-scored metrics (the head
    manifest's ``judge_metrics``) are fed by ``passed``. A quality metric with no usable
    result in head is left out with a note; one missing from base is reported with
    ``n = 0``, no interval and a ``skipped_reason``. With no base run (``None``, or a
    stand-in run with no outputs and no scores) every metric is skipped with
    ``NO_BASE_REASON`` and the error rate is head's own. An errored case is never
    counted as a failed result: it leaves the pairing and a note says so.
    """
    if base is not None and not base.outputs and not base.scores:
        base = None
    other = base or RunResult(manifest=head.manifest, outputs=[], scores=[])
    ctx = _Context(clusters={**other.clusters, **head.clusters}, gate=gate, limits=_limits(gate))
    notes: list[str] = [] if base else [f"comparison skipped: {NO_BASE_REASON}"]
    metrics = sorted(aggregate.quality_metrics(other) | aggregate.quality_metrics(head))
    drafts: list[_Draft] = []
    for metric in [*metrics, *aggregate.DERIVED_METRICS]:
        draft = _compare_metric(metric, base, head, ctx, notes)
        if draft is not None:
            drafts.append(draft)
    if base is not None:
        notes += aggregate.skip_notes([d.delta for d in drafts])
    threshold = _detect_threshold(gate, drafts, ctx)
    failures, safety_notes = aggregate.safety_report(other, head)
    base_ids, head_ids = aggregate.case_ids(other), aggregate.case_ids(head)
    rates = [aggregate.error_rate(r) for r in ([base] if base else []) + [head]]
    return Comparison(
        deltas=[_with_detectable(d, ctx, threshold) for d in drafts],
        added=sorted(head_ids - base_ids),
        removed=sorted(base_ids - head_ids),
        safety_failures=failures,
        safety_unchecked=aggregate.safety_unchecked(head),
        error_rate=max(rates),
        notes=notes + aggregate.run_notes(base, head) + safety_notes,
    )


def judge_blocking(head: RunManifest) -> dict[str, bool]:
    """For each judge-scored metric, whether its judge may fail the gate."""
    result: dict[str, bool] = {}
    for metric in head.judge_metrics:
        cal = head.calibrations.get(metric)
        result[metric] = judge_can_block(
            cal,
            head.rubric_hashes.get(metric, ""),
            head.models.get(f"judge:{metric}", ""),
            threshold=cal.threshold if cal is not None else 1.0,
        )
    return result


def _limits(gate: GateSpec) -> dict[str, float]:
    limits: dict[str, float] = {}
    for name, rule in gate.metrics.items():
        limit = rule.max_rise if name in LOWER_IS_BETTER else rule.max_drop
        if limit is not None:
            limits[name] = max(0.0, limit)
    return limits


def _detect_threshold(gate: GateSpec, drafts: list[_Draft], ctx: _Context) -> float:
    """``1 - (1 - p_threshold) / m`` over the ``m`` metrics in the gate's Holm family.

    The family is what ``gate.decide`` steps down over: gated metrics with a comparison
    rule that are present here and not skipped. The first Holm step tests at
    ``alpha / m``, so this keeps the printed detectable drop from being optimistic.
    """
    m = sum(1 for d in drafts if d.delta.metric in ctx.limits and d.delta.skipped_reason is None)
    return 1.0 - (1.0 - gate.p_threshold) / max(1, m)


# --------------------------------------------------------------------------
# One metric
# --------------------------------------------------------------------------


def _compare_metric(
    metric: str, base: RunResult | None, head: RunResult, ctx: _Context, notes: list[str]
) -> _Draft | None:
    judge = metric in head.manifest.judge_metrics
    head_cases = _case_values(head, metric, judge)
    base_cases = _case_values(base, metric, judge) if base is not None else {}
    if not head_cases:
        if base_cases:
            notes.append(f"{metric}: no usable result in head; not compared")
        return None
    base_side, head_side = _side(base_cases, ctx.clusters), _side(head_cases, ctx.clusters)
    pairing = _pair(base_side, head_side, ctx.clusters)
    kind = _kind(metric, base_side, head_side)
    raw = _metric_delta(metric, kind, pairing, (base_side, head_side), ctx.gate)
    reason = _override_reason(metric, base, head, raw)
    if reason is not None:
        raw = raw.model_copy(update={"skipped_reason": reason})
    d, scale = _maybe_correct(raw, head, (len(base_side.units), len(head_side.units)), notes)
    d = d.model_copy(update=_reliability(metric, head, notes))
    return _Draft(delta=d, kind=kind, pairing=pairing, scale=scale)


def _override_reason(
    metric: str, base: RunResult | None, head: RunResult, d: MetricDelta
) -> str | None:
    if base is None:
        return NO_BASE_REASON
    judge = metric in head.manifest.judge_metrics
    if judge and d.skipped_reason is None and _judge_changed(metric, base, head):
        return "the judge rubric or model changed between base and head"
    return None


def _reliability(metric: str, head: RunResult, notes: list[str]) -> dict[str, float | None]:
    if metric in LOWER_IS_BETTER:
        return {"pass_k": None, "consistency": None}
    trials = head.manifest.trials
    pass_k, consistency = aggregate.reliability(head, metric, trials)
    excluded = aggregate.reliability_excluded(head, metric, trials)
    if excluded:
        notes.append(
            f"{metric}: pass_k and consistency leave out {excluded} case(s) with an errored trial"
        )
    return {"pass_k": pass_k, "consistency": consistency}


def _judge_changed(metric: str, base: RunResult, head: RunResult) -> bool:
    key = f"judge:{metric}"
    b, h = base.manifest, head.manifest
    return b.rubric_hashes.get(metric) != h.rubric_hashes.get(metric) or b.models.get(
        key
    ) != h.models.get(key)


def _case_values(run: RunResult, metric: str, judge: bool) -> dict[str, float]:
    if metric in aggregate.DERIVED_METRICS:
        return aggregate.derived_case_values(run, metric)
    return aggregate.metric_case_values(run, metric, judge=judge)


def _side(cases: dict[str, float], clusters: Mapping[str, str]) -> _Side:
    return _Side(cases=cases, units=aggregate.to_units(cases, clusters))


def _pair(base: _Side, head: _Side, clusters: Mapping[str, str]) -> _Pairing:
    """Units built from the cases scored on both sides, so the pairing is exact."""
    members = aggregate.unit_members(base.cases.keys() & head.cases.keys(), clusters)
    keys = sorted(members)

    def unit_mean(side: _Side, key: str) -> float:
        return math.fsum(side.cases[c] for c in members[key]) / len(members[key])

    return _Pairing(
        base=tuple(unit_mean(base, k) for k in keys),
        head=tuple(unit_mean(head, k) for k in keys),
        members=tuple(tuple(members[k]) for k in keys),
    )


def _kind(metric: str, base: _Side, head: _Side) -> MetricKind:
    if metric in LOWER_IS_BETTER:
        return "graded"
    values = [*base.units.values(), *head.units.values()]
    return "binary" if all(v in (0.0, 1.0) for v in values) else "graded"


def _metric_delta(
    metric: str, kind: MetricKind, pairing: _Pairing, sides: tuple[_Side, _Side], gate: GateSpec
) -> MetricDelta:
    stats = _paired_stats(kind, pairing, gate, lower_is_better=metric in LOWER_IS_BETTER)
    finite = pairing.n > 0 and math.isfinite(stats.low) and math.isfinite(stats.high)
    flipped_to_fail, flipped_to_pass = _flips(kind, pairing)
    return MetricDelta(
        metric=metric,
        kind=kind,
        base=sides[0].level,
        head=sides[1].level,
        delta=stats.delta,
        low=stats.low if finite else None,
        high=stats.high if finite else None,
        p_worse=stats.p_worse,
        n=pairing.n,
        flipped_to_fail=flipped_to_fail,
        flipped_to_pass=flipped_to_pass,
        skipped_reason=_skip_reason(pairing.n, finite, gate),
    )


def _skip_reason(n: int, finite: bool, gate: GateSpec) -> str | None:
    if n == 0:
        return "no unit is scored in both runs"
    if n < gate.min_shared_cases:
        return f"only {n} shared units (need {gate.min_shared_cases})"
    if not finite:
        return "a single shared unit gives no interval"
    return None


def _paired_stats(
    kind: MetricKind, pairing: _Pairing, gate: GateSpec, *, lower_is_better: bool
) -> Paired:
    """``stats.paired.paired_change``: raw ``delta``, ``p_worse`` from the worse tail."""
    if pairing.n == 0:
        return Paired(delta=0.0, low=0.0, high=0.0, p_worse=0.0)
    return paired_change(
        pairing.base,
        pairing.head,
        binary=kind == "binary",
        lower_is_better=lower_is_better,
        draws=gate.draws,
        seed=gate.seed,
        level=LEVEL,
    )


def _flips(kind: MetricKind, pairing: _Pairing) -> tuple[list[str], list[str]]:
    """Case ids of binary units that went from pass to fail, and from fail to pass."""
    if kind != "binary":
        return [], []
    to_fail: list[str] = []
    to_pass: list[str] = []
    for b, h, ids in zip(pairing.base, pairing.head, pairing.members, strict=True):
        if b > h:
            to_fail.extend(ids)
        elif h > b:
            to_pass.extend(ids)
    return sorted(to_fail), sorted(to_pass)


# --------------------------------------------------------------------------
# Detectable drop
# --------------------------------------------------------------------------


def _with_detectable(draft: _Draft, ctx: _Context, threshold: float) -> MetricDelta:
    """The detectable drop at the Holm-adjusted threshold, tolerance included."""
    d = draft.delta
    if d.skipped_reason is not None or not 0.5 <= threshold < 1.0:
        return d
    limit = ctx.limits.get(d.metric, 0.0)
    # A corrected change is the raw one times ``scale`` (1 / J), so the gate's tolerance
    # on it is ``limit / scale`` in raw units; the drop found is scaled back.
    rule = {"power": DETECT_POWER, "p_threshold": threshold, "max_drop": limit / draft.scale}
    if draft.kind == "graded":
        drop = diffs_detectable_drop(draft.pairing.diffs, **rule)
    else:
        discordant = sum(
            b != h for b, h in zip(draft.pairing.base, draft.pairing.head, strict=True)
        )
        drop = observed_detectable_drop(draft.pairing.n, discordant, seed=ctx.gate.seed, **rule)
    return d.model_copy(update={"detectable_drop": None if drop is None else drop * draft.scale})


# --------------------------------------------------------------------------
# Judge correction
# --------------------------------------------------------------------------


def _usable_calibration(d: MetricDelta, head: RunResult, notes: list[str]) -> Calibration | None:
    manifest = head.manifest
    cal = manifest.calibrations.get(d.metric)
    if d.metric not in manifest.judge_metrics or cal is None:
        return None
    current = cal.rubric_hash == manifest.rubric_hashes.get(d.metric) and cal.model == (
        manifest.models.get(f"judge:{d.metric}")
    )
    if not current:
        notes.append(f"{d.metric}: calibration is for another rubric or judge; reported raw")
        return None
    if youden(cal) <= 0 or min(cal.n0, cal.n1) < 1:
        notes.append(f"{d.metric}: judge calibration cannot correct scores; reported raw")
        return None
    return cal


def _maybe_correct(
    d: MetricDelta, head: RunResult, units: tuple[int, int], notes: list[str]
) -> tuple[MetricDelta, float]:
    """Bias-correct a calibrated judge metric; returns it and the factor on the change.

    Levels go through ``corrected`` with ``n`` equal to each side's unit count; the
    change and its interval go through ``stats.correction.corrected_change`` (scaled by
    ``1 / J`` and widened for the uncertainty in ``J``). ``p_worse`` is unchanged
    (dividing by a positive ``J`` keeps every sign), so it does not include the
    calibration uncertainty; ``gate.decide`` therefore also asks the corrected interval
    to exclude zero before it fails one. The corrected levels cover each run's own
    units, so ``head - base`` need not equal the paired ``delta``.
    """
    cal = _usable_calibration(d, head, notes)
    if cal is None:
        return d, 1.0
    change, low, high = corrected_change(d.delta, d.low, d.high, cal, LEVEL)
    base_units, head_units = units
    update: dict[str, object] = {
        "base": corrected(d.base, base_units, cal)[0] if base_units else d.base,
        "head": corrected(d.head, head_units, cal)[0],
        "delta": change,
        "low": low,
        "high": high,
        "corrected": True,
    }
    return d.model_copy(update=update), 1.0 / youden(cal)

"""Compare a head run with a base run, metric by metric, on the units both share.

Aggregation follows "Metric aggregation" in AGENTS.md; the per-run reductions live in
``kasauti.aggregate``. Binary metrics use the paired Dirichlet comparison and graded
metrics the paired comparison from ``kasauti.stats.paired``.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from statistics import NormalDist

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
from kasauti.stats._special import t_ppf
from kasauti.stats.paired import Paired, paired_binary, paired_graded
from kasauti.stats.power import detectable_drop

# The detectable drop is the smallest true drop caught this often.
DETECT_POWER = 0.8
# Interval level used for the calibration widening, matching the paired_* defaults.
LEVEL = 0.95
# Pseudo-trials added to q0 and q1 before their variance is taken, as in corrected().
_CAL_PSEUDO = 2.0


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
    # Blocking probability used for the detectable drop, adjusted for the Holm family.
    detect_threshold: float


def compare(base: RunResult, head: RunResult, gate: GateSpec) -> Comparison:
    """Compare ``head`` against ``base`` under the aggregation conventions.

    ``base`` and ``head`` levels are means over each run's own units, so the head
    floor covers added cases too; ``delta``, its interval and ``p_worse`` come from the
    paired comparison over shared units only. Clusters come from the head run's map,
    falling back to base for cases head does not map. Judge-scored metrics (the head
    manifest's ``judge_metrics``) are fed by ``passed``. A quality metric with no
    usable result in head is left out with a note; one missing from base is reported
    with ``n = 0``, no interval and a ``skipped_reason``.
    """
    ctx = _Context(
        clusters={**base.clusters, **head.clusters},
        gate=gate,
        detect_threshold=_detect_threshold(gate),
    )
    notes: list[str] = []
    deltas: list[MetricDelta] = []
    metrics = sorted(aggregate.quality_metrics(base) | aggregate.quality_metrics(head))
    for metric in [*metrics, *aggregate.DERIVED_METRICS]:
        d = _compare_metric(metric, base, head, ctx, notes)
        if d is not None:
            deltas.append(d)
    failures, safety_notes = _safety(base, head)
    base_ids, head_ids = aggregate.case_ids(base), aggregate.case_ids(head)
    return Comparison(
        deltas=deltas,
        added=sorted(head_ids - base_ids),
        removed=sorted(base_ids - head_ids),
        safety_failures=failures,
        error_rate=max(aggregate.error_rate(base), aggregate.error_rate(head)),
        notes=notes + safety_notes,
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


def _detect_threshold(gate: GateSpec) -> float:
    """``1 - (1 - p_threshold) / m`` over the ``m`` gated comparison metrics.

    The Holm step-down tests the first metric at ``alpha / m``, so this keeps the
    printed detectable drop from being optimistic for a suite with several rules.
    """
    m = sum(
        1
        for name, rule in gate.metrics.items()
        if (rule.max_rise if name in LOWER_IS_BETTER else rule.max_drop) is not None
    )
    return 1.0 - (1.0 - gate.p_threshold) / max(1, m)


# --------------------------------------------------------------------------
# One metric
# --------------------------------------------------------------------------


def _compare_metric(
    metric: str, base: RunResult, head: RunResult, ctx: _Context, notes: list[str]
) -> MetricDelta | None:
    judge = metric in head.manifest.judge_metrics
    base_cases, head_cases = _case_values(base, metric, judge), _case_values(head, metric, judge)
    if not head_cases:
        if base_cases:
            notes.append(f"{metric}: no usable result in head; not compared")
        return None
    base_side, head_side = _side(base_cases, ctx.clusters), _side(head_cases, ctx.clusters)
    raw = _metric_delta(metric, base_side, head_side, ctx)
    if judge and raw.skipped_reason is None and _judge_changed(metric, base, head):
        reason = "the judge rubric or model changed between base and head"
        raw = raw.model_copy(update={"skipped_reason": reason, "detectable_drop": None})
    units = (len(base_side.units), len(head_side.units))
    pass_k, consistency = (None, None)
    if metric not in LOWER_IS_BETTER:
        pass_k, consistency = aggregate.reliability(head, metric, head.manifest.trials)
    d = _maybe_correct(raw, head, units, notes)
    if d.skipped_reason is not None:
        notes.append(f"{metric}: comparison rule skipped: {d.skipped_reason}")
    return d.model_copy(update={"pass_k": pass_k, "consistency": consistency})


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


def _metric_delta(metric: str, base: _Side, head: _Side, ctx: _Context) -> MetricDelta:
    pairing = _pair(base, head, ctx.clusters)
    kind = _kind(metric, base, head)
    stats = _paired_stats(kind, pairing, ctx.gate)
    p_worse = 1.0 - stats.p_worse if metric in LOWER_IS_BETTER else stats.p_worse
    finite = math.isfinite(stats.low) and math.isfinite(stats.high)
    flipped_to_fail, flipped_to_pass = _flips(kind, pairing)
    skipped = _skip_reason(pairing.n, finite, ctx.gate)
    return MetricDelta(
        metric=metric,
        kind=kind,
        base=base.level,
        head=head.level,
        delta=stats.delta,
        low=stats.low if finite and pairing.n else None,
        high=stats.high if finite and pairing.n else None,
        p_worse=p_worse,
        n=pairing.n,
        detectable_drop=None if skipped else _detectable(kind, pairing, ctx),
        flipped_to_fail=flipped_to_fail,
        flipped_to_pass=flipped_to_pass,
        skipped_reason=skipped,
    )


def _skip_reason(n: int, finite: bool, gate: GateSpec) -> str | None:
    if n == 0:
        return "no unit is scored in both runs"
    if n < gate.min_shared_cases:
        return f"only {n} shared units; the rule needs at least {gate.min_shared_cases}"
    if not finite:
        return "a single shared unit gives no interval"
    return None


def _counts(pairing: _Pairing) -> tuple[int, int, int, int]:
    pairs = list(zip(pairing.base, pairing.head, strict=True))
    n11 = sum(b == 1.0 and h == 1.0 for b, h in pairs)
    n10 = sum(b == 1.0 and h == 0.0 for b, h in pairs)
    n01 = sum(b == 0.0 and h == 1.0 for b, h in pairs)
    return n11, n10, n01, len(pairs) - n11 - n10 - n01


def _paired_stats(kind: MetricKind, pairing: _Pairing, gate: GateSpec) -> Paired:
    if pairing.n == 0:
        return Paired(delta=0.0, low=0.0, high=0.0, p_worse=0.5)
    if kind == "binary":
        return paired_binary(*_counts(pairing), draws=gate.draws, seed=gate.seed)
    return paired_graded(pairing.diffs, level=LEVEL)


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


def _detectable(kind: MetricKind, pairing: _Pairing, ctx: _Context) -> float | None:
    """The detectable drop at the Holm-adjusted threshold; None when none exists."""
    threshold = ctx.detect_threshold
    if pairing.n == 0 or not 0.5 <= threshold < 1.0:
        return None
    if kind == "graded":
        return _graded_detectable(pairing.diffs, threshold)
    _, n10, n01, _ = _counts(pairing)
    discordance = (n10 + n01) / pairing.n
    if discordance >= 1.0:
        return None
    drop = detectable_drop(
        pairing.n, discordance, power=DETECT_POWER, seed=ctx.gate.seed, p_threshold=threshold
    )
    return drop if math.isfinite(drop) else None


def _graded_detectable(diffs: list[float], threshold: float) -> float | None:
    """Smallest true mean change a one-sided paired t-test would catch with 80% power.

    The standard paired-t power formula, with the suite's own spread of differences:
    ``(t_{threshold, n-1} + t_{power, n-1}) * sd / sqrt(n)``, where ``threshold`` is the
    Holm-adjusted blocking probability (one-sided level ``1 - threshold``). None when
    fewer than two units or zero spread leave the spread unknown.
    """
    n = len(diffs)
    if n < 2:
        return None
    mean = math.fsum(diffs) / n
    sd = math.sqrt(math.fsum((d - mean) ** 2 for d in diffs) / (n - 1))
    if sd == 0.0:
        return None
    df = n - 1
    drop = (t_ppf(threshold, df) + t_ppf(DETECT_POWER, df)) * sd / math.sqrt(n)
    return drop if math.isfinite(drop) else None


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
    if cal.q0 + cal.q1 - 1 <= 0 or min(cal.n0, cal.n1) < 1:
        notes.append(f"{d.metric}: judge calibration cannot correct scores; reported raw")
        return None
    return cal


def _adjusted_var(rate: float, n: int) -> float:
    adj = (rate * n + _CAL_PSEUDO / 2) / (n + _CAL_PSEUDO)
    return adj * (1 - adj) / (n + _CAL_PSEUDO)


def _maybe_correct(
    d: MetricDelta, head: RunResult, units: tuple[int, int], notes: list[str]
) -> MetricDelta:
    """Bias-correct a calibrated judge metric with the head run's calibration.

    Levels go through ``corrected`` with ``n`` equal to each side's unit count. The
    change and its interval are scaled by ``1 / J`` (``J = q0 + q1 - 1``), then each
    half-width is widened by the delta-method term for the uncertainty in ``J``:
    ``z * |delta / J| * sd(J) / J``, with ``q0`` and ``q1`` shrunk by two pseudo-labels
    as ``corrected`` does. ``p_worse`` is unchanged, since dividing by a positive ``J``
    keeps the sign of every draw; the calibration uncertainty shows in the interval.
    The corrected levels cover each run's own units, so ``head - base`` need not equal
    the paired ``delta``.
    """
    cal = _usable_calibration(d, head, notes)
    if cal is None:
        return d
    youden = cal.q0 + cal.q1 - 1
    sd_youden = math.sqrt(_adjusted_var(cal.q0, cal.n0) + _adjusted_var(cal.q1, cal.n1))
    z = NormalDist().inv_cdf(0.5 + LEVEL / 2)
    change = d.delta / youden
    extra = z * abs(change) * sd_youden / youden
    base_units, head_units = units
    update: dict[str, object] = {
        "base": corrected(d.base, base_units, cal)[0] if base_units else d.base,
        "head": corrected(d.head, head_units, cal)[0],
        "delta": change,
        "detectable_drop": None if d.detectable_drop is None else d.detectable_drop / youden,
        "corrected": True,
    }
    if d.low is not None and d.high is not None:
        update["low"] = max(-1.0, change - math.hypot((d.delta - d.low) / youden, extra))
        update["high"] = min(1.0, change + math.hypot((d.high - d.delta) / youden, extra))
    return d.model_copy(update=update)


# --------------------------------------------------------------------------
# Safety
# --------------------------------------------------------------------------


def _safety(base: RunResult, head: RunResult) -> tuple[list[str], list[str]]:
    """Head safety failures as ``<case id>: <check> (trial <n>)``, plus a pre-dating note.

    A failure whose case and check also fail in base, on any trial, still counts: the
    note says it pre-dates this change.
    """
    head_failures = aggregate.safety_failures(head)
    failures = [f"{case}: {check} (trial {trial})" for case, check, trial in head_failures]
    in_base = {(case, check) for case, check, _ in aggregate.safety_failures(base)}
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

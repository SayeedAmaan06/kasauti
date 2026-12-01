"""Turn a comparison into a verdict, following "Gate order" in AGENTS.md.

The first rule that matches wins: ``error`` (error rate over the limit, then any
unchecked safety case), then ``fail``, then ``warn``, then ``pass``. The comparison
rule (``max_drop`` / ``max_rise``) is judged as a family: a Holm step-down over every
gated metric with such a rule that was not skipped, with ``p = 1 - p_worse`` and
``alpha = 1 - gate.p_threshold``. The ``cost_usd`` and ``latency_ms`` ``max_rise``
rules are members of that family too. Safety, ``min``, ``max`` and the error rule sit
outside it. A gated metric with no head results fails. A judge-corrected metric fails
on a drop only when its corrected interval also lies wholly on the worse side of zero,
because ``p_worse`` does not include the calibration uncertainty; otherwise it warns. A
safety-tier case present in base and absent from head (``Comparison.safety_removed``)
warns. ``min_pass_k`` and
``min_consistency`` are floors outside the step-down; with one trial they only warn.
When no gated comparison rule could be applied (no base run, or every one skipped) the
first reason says so, and a gate with at least one such rule warns instead of passing. Cases
scored in base whose every head trial errored (``Comparison.errored_in_head_only``) warn,
so a crash under ``max_error_rate`` is never a quiet pass. Each reason appears once.
Reasons name the metric and its numbers, never case inputs or outputs.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

from kasauti.aggregate import listed, removed_safety_note
from kasauti.compare import NO_BASE_REASON
from kasauti.models import (
    EXIT_ERROR,
    EXIT_FAIL,
    EXIT_OK,
    LOWER_IS_BETTER,
    Comparison,
    GateSpec,
    MetricDelta,
    MetricGate,
    Verdict,
)
from kasauti.stats.multiple import holm_reject

Severity = Literal["fail", "warn", "info"]
# The warn reason when the gate has a comparison rule and none of them could be applied.
SKIPPED_WARNING = (
    "no max_drop or max_rise rule could be applied, so this change is not shown to be "
    "safe to merge; floors and safety still apply"
)
_JUDGE_CAP = " (capped at warn: its judge is not calibrated to block)"


@dataclass(frozen=True)
class _Finding:
    severity: Severity
    text: str
    metric: str | None = None


def decide(
    cmp: Comparison, gate: GateSpec, *, judge_blocking: Mapping[str, bool] | None = None
) -> Verdict:
    """The gate's verdict on ``cmp``.

    ``judge_blocking`` maps judge-scored metrics to whether their judge may block
    (see ``kasauti.compare.judge_blocking``); a metric mapped to False can only warn.
    Metrics it does not name are not capped, so callers pass it for judge metrics.
    """
    if not 0.0 < gate.p_threshold < 1.0:
        raise ValueError("gate p_threshold must lie strictly between 0 and 1")
    if cmp.error_rate > gate.max_error_rate:
        reason = (
            f"error_rate: {cmp.error_rate:.1%} of outputs hit a target or judge error, "
            f"above max_error_rate {gate.max_error_rate:.1%}; quality changes are not judged"
        )
        return Verdict(status="error", reasons=[reason], exit_code=EXIT_ERROR)
    if cmp.safety_unchecked:
        reason = (
            f"safety: {len(cmp.safety_unchecked)} safety case(s) were not checked because "
            f"head errored or produced no check result: {', '.join(cmp.safety_unchecked)}"
        )
        return Verdict(status="error", reasons=[reason], exit_code=EXIT_ERROR)
    by_metric = {d.metric: d for d in cmp.deltas}
    findings = [_Finding("fail", f"safety: {failure}") for failure in cmp.safety_failures]
    if cmp.safety_removed:
        findings.append(_Finding("warn", removed_safety_note(cmp.safety_removed)))
    if cmp.errored_in_head_only:
        findings.append(_Finding("warn", _head_only_errors(cmp.errored_in_head_only)))
    summary = _skip_summary(by_metric, gate)
    findings += _rule_findings(by_metric, gate)
    findings += _drop_findings(by_metric, gate, quiet=summary is not None)
    if summary is not None and _has_comparison_rule(gate):
        # A comparison rule that never ran is not evidence of no change: never a quiet pass.
        findings.append(_Finding("warn", SKIPPED_WARNING))
    blocking = judge_blocking or {}
    return _verdict([_cap(f, blocking) for f in findings], _pass_reason(gate), summary)


def _head_only_errors(ids: list[str]) -> str:
    return (
        f"errors: {len(ids)} case(s) scored in base errored on every head trial and left "
        f"the comparison: {listed(ids)}"
    )


def _has_comparison_rule(gate: GateSpec) -> bool:
    return any(_limit(name, rule) is not None for name, rule in gate.metrics.items())


def _pass_reason(gate: GateSpec) -> str:
    return "every gated metric is within its limits" if gate.metrics else "no metric is gated"


def _skip_summary(by_metric: Mapping[str, MetricDelta], gate: GateSpec) -> str | None:
    """``comparison skipped: <why>`` when no gated comparison rule could be applied.

    That is when there is no base run, or when every gated metric with a comparison rule
    was skipped (under ``min_shared_cases``, for instance). Each reason appears once.
    """
    if any(d.skipped_reason == NO_BASE_REASON for d in by_metric.values()):
        return f"comparison skipped: {NO_BASE_REASON}"
    gated = [
        by_metric[name]
        for name, rule in sorted(gate.metrics.items())
        if name in by_metric and _limit(name, rule) is not None
    ]
    reasons = [d.skipped_reason for d in gated if d.skipped_reason is not None]
    if not gated or len(reasons) < len(gated):
        return None
    return "comparison skipped: " + "; ".join(dict.fromkeys(reasons))


def _cap(finding: _Finding, judge_blocking: Mapping[str, bool]) -> _Finding:
    if finding.severity != "fail" or finding.metric is None:
        return finding
    if judge_blocking.get(finding.metric, True):
        return finding
    return _Finding("warn", finding.text + _JUDGE_CAP, finding.metric)


def _verdict(findings: list[_Finding], pass_reason: str, summary: str | None) -> Verdict:
    """The verdict of the strongest severity, each reason text emitted once.

    A skip ``summary`` comes first whatever the status, since floors and safety still
    applied; on a pass it replaces the "within its limits" line.
    """

    def texts(severity: Severity) -> list[str]:
        return list(dict.fromkeys(f.text for f in findings if f.severity == severity))

    fails, warns, infos = texts("fail"), texts("warn"), texts("info")
    lead = [summary] if summary else []
    if fails:
        return Verdict(status="fail", reasons=lead + fails + warns + infos, exit_code=EXIT_FAIL)
    if warns:
        return Verdict(status="warn", reasons=lead + warns + infos, exit_code=EXIT_OK)
    first = f"{summary}; floors and safety still apply" if summary else pass_reason
    return Verdict(status="pass", reasons=[first, *infos], exit_code=EXIT_OK)


# --------------------------------------------------------------------------
# Level rules and configuration checks, outside the Holm family
# --------------------------------------------------------------------------


def _rule_findings(by_metric: Mapping[str, MetricDelta], gate: GateSpec) -> list[_Finding]:
    findings: list[_Finding] = []
    for name, rule in sorted(gate.metrics.items()):
        findings += _direction_findings(name, rule)
        d = by_metric.get(name)
        if d is None:
            # No metric attached: a missing result is not a judge measurement, so no cap.
            text = f"{name}: the metric is gated but head produced no results for it"
            findings.append(_Finding("fail", text))
            continue
        if rule.min is not None and d.head < rule.min:
            text = f"{name}: head {d.head:.4g} is under min {rule.min:g} (base {d.base:.4g})"
            findings.append(_Finding("fail", text, name))
        if rule.max is not None and d.head > rule.max:
            text = f"{name}: head {d.head:.4g} is over max {rule.max:g} (base {d.base:.4g})"
            findings.append(_Finding("fail", text, name))
        findings += _reliability_findings(d, rule)
    return findings


def _reliability_findings(d: MetricDelta, rule: MetricGate) -> list[_Finding]:
    """``min_pass_k`` and ``min_consistency``: floors on head, outside the Holm family."""
    findings: list[_Finding] = []
    floors = [
        ("pass_k", "min_pass_k", rule.min_pass_k, d.pass_k),
        ("consistency", "min_consistency", rule.min_consistency, d.consistency),
    ]
    for label, key, floor, value in floors:
        if floor is None:
            continue
        if value is None:
            text = (
                f"{d.metric}: {key} {floor:g} is not checked: {label} needs trials above 1 "
                "and at least one case with every trial usable"
            )
            findings.append(_Finding("warn", text, d.metric))
        elif value < floor:
            text = f"{d.metric}: {label} {value:.4g} is under {key} {floor:g}"
            findings.append(_Finding("fail", text, d.metric))
    return findings


def _direction_findings(name: str, rule: MetricGate) -> list[_Finding]:
    """A comparison rule set in the wrong direction is ignored, and said so."""
    if name in LOWER_IS_BETTER and rule.max_drop is not None:
        text = f"{name}: max_drop is ignored; {name} is lower-is-better, use max_rise"
        return [_Finding("warn", text, name)]
    if name not in LOWER_IS_BETTER and rule.max_rise is not None:
        text = f"{name}: max_rise is ignored; {name} is higher-is-better, use max_drop"
        return [_Finding("warn", text, name)]
    return []


# --------------------------------------------------------------------------
# The comparison rule, under the Holm step-down
# --------------------------------------------------------------------------


def _limit(name: str, rule: MetricGate) -> float | None:
    return rule.max_rise if name in LOWER_IS_BETTER else rule.max_drop


def _drop_findings(
    by_metric: Mapping[str, MetricDelta], gate: GateSpec, *, quiet: bool = False
) -> list[_Finding]:
    """Holm step-down findings; ``quiet`` leaves out per-metric skip lines (summarised)."""
    findings: list[_Finding] = []
    family: list[tuple[MetricDelta, float]] = []
    for name, rule in sorted(gate.metrics.items()):
        d, limit = by_metric.get(name), _limit(name, rule)
        if d is None or limit is None:
            continue
        if d.skipped_reason is not None:
            if not quiet:
                text = f"{name}: comparison rule skipped: {d.skipped_reason}"
                findings.append(_Finding("info", text))
            continue
        family.append((d, limit))
    alpha = 1.0 - gate.p_threshold
    rejected = holm_reject([1.0 - d.p_worse for d, _ in family], alpha)
    for (d, limit), survives in zip(family, rejected, strict=True):
        holm = f"the Holm step-down at alpha {alpha:.3g} over {len(family)} gated metric(s)"
        finding = _judge_change(d, limit, survives=survives, holm=holm, gate=gate)
        if finding is not None:
            findings.append(finding)
    return findings


def _judge_change(
    d: MetricDelta, limit: float, *, survives: bool, holm: str, gate: GateSpec
) -> _Finding | None:
    rising = d.metric in LOWER_IS_BETTER
    worse_by = d.delta if rising else -d.delta
    if worse_by <= limit:
        return None
    word, rule = ("rise", "max_rise") if rising else ("drop", "max_drop")
    head = (
        f"{d.metric}: the estimated {word} {d.delta:+.4g} ({_interval(d)}, {d.n} units) "
        f"is beyond {rule} {limit:g}"
    )
    evidence = f"P(head is worse at all) {d.p_worse:.3f}"
    if survives:
        text = f"{head}, and the evidence that head is worse is strong: {evidence} survives {holm}"
        if d.corrected:
            return _corrected_finding(d, text, rising=rising, gate=gate)
        return _Finding("fail", text, d.metric)
    severity: Severity = "fail" if gate.on_inconclusive == "fail" else "warn"
    tail = "; on_inconclusive is fail" if severity == "fail" else ""
    text = (
        f"{head}, but the evidence that head is worse is weak: {evidence} does not "
        f"survive {holm}{tail}"
    )
    return _Finding(severity, text, d.metric)


def _corrected_finding(d: MetricDelta, text: str, *, rising: bool, gate: GateSpec) -> _Finding:
    """A judge-corrected drop fails only when its corrected interval excludes zero.

    The interval was widened for the calibration noise but ``p_worse`` was not, so the
    probability alone overstates the evidence for a corrected metric.
    """
    caveat = "; this probability does not include calibration uncertainty"
    if rising:
        wholly_worse = d.low is not None and d.low > 0.0
    else:
        wholly_worse = d.high is not None and d.high < 0.0
    if wholly_worse:
        return _Finding("fail", f"{text}{caveat}, and the corrected interval excludes 0", d.metric)
    # The evidence is inconclusive once calibration noise is counted: same severity as a
    # drop whose evidence did not survive, so stronger evidence never gives a milder verdict.
    severity: Severity = "fail" if gate.on_inconclusive == "fail" else "warn"
    tail = f"{caveat}, and the calibration-corrected interval reaches 0, so it is inconclusive"
    if severity == "fail":
        tail += "; on_inconclusive is fail"
    return _Finding(severity, f"{text}{tail}", d.metric)


def _interval(d: MetricDelta) -> str:
    if d.low is None or d.high is None:
        return "no interval"
    return f"interval {d.low:+.4g} to {d.high:+.4g}"

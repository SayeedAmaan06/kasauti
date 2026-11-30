"""Turn a comparison into a verdict, following "Gate order" in AGENTS.md.

The first rule that matches wins: ``error`` (error rate over the limit, then any
unchecked safety case), then ``fail``, then ``warn``, then ``pass``. The comparison
rule (``max_drop`` / ``max_rise``) is judged as a family: a Holm step-down over every
gated metric with such a rule that was not skipped, with ``p = 1 - p_worse`` and
``alpha = 1 - gate.p_threshold``. The ``cost_usd`` and ``latency_ms`` ``max_rise``
rules are members of that family too. Safety, ``min``, ``max`` and the error rule sit
outside it. A gated metric with no head results fails. Reasons name the metric and its
numbers, never case inputs or outputs.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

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
    findings += _rule_findings(by_metric, gate)
    findings += _drop_findings(by_metric, gate)
    blocking = judge_blocking or {}
    pass_reason = (
        "every gated metric is within its limits" if gate.metrics else "no metric is gated"
    )
    return _verdict([_cap(f, blocking) for f in findings], pass_reason)


def _cap(finding: _Finding, judge_blocking: Mapping[str, bool]) -> _Finding:
    if finding.severity != "fail" or finding.metric is None:
        return finding
    if judge_blocking.get(finding.metric, True):
        return finding
    return _Finding("warn", finding.text + _JUDGE_CAP, finding.metric)


def _verdict(findings: list[_Finding], pass_reason: str) -> Verdict:
    def texts(severity: Severity) -> list[str]:
        return [f.text for f in findings if f.severity == severity]

    fails, warns, infos = texts("fail"), texts("warn"), texts("info")
    if fails:
        return Verdict(status="fail", reasons=fails + warns + infos, exit_code=EXIT_FAIL)
    if warns:
        return Verdict(status="warn", reasons=warns + infos, exit_code=EXIT_OK)
    reasons = [pass_reason, *infos]
    return Verdict(status="pass", reasons=reasons, exit_code=EXIT_OK)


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


def _drop_findings(by_metric: Mapping[str, MetricDelta], gate: GateSpec) -> list[_Finding]:
    findings: list[_Finding] = []
    family: list[tuple[MetricDelta, float]] = []
    for name, rule in sorted(gate.metrics.items()):
        d, limit = by_metric.get(name), _limit(name, rule)
        if d is None or limit is None:
            continue
        if d.skipped_reason is not None:
            findings.append(
                _Finding("info", f"{name}: comparison rule skipped: {d.skipped_reason}")
            )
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
        return _Finding("fail", text, d.metric)
    severity: Severity = "fail" if gate.on_inconclusive == "fail" else "warn"
    tail = "; on_inconclusive is fail" if severity == "fail" else ""
    text = (
        f"{head}, but the evidence that head is worse is weak: {evidence} does not "
        f"survive {holm}{tail}"
    )
    return _Finding(severity, text, d.metric)


def _interval(d: MetricDelta) -> str:
    if d.low is None or d.high is None:
        return "no interval"
    return f"interval {d.low:+.4g} to {d.high:+.4g}"

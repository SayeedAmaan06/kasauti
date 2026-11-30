"""Comparison, verdict and reports: shared by ``compare``, ``gate``, ``report`` and ``ci``."""

from __future__ import annotations

from collections.abc import Mapping

from kasauti import aggregate
from kasauti.compare import compare, judge_blocking
from kasauti.files import ComparisonFile
from kasauti.gate import decide
from kasauti.models import (
    EXIT_ERROR,
    EXIT_OK,
    Case,
    Comparison,
    GateSpec,
    RunResult,
    Verdict,
)
from kasauti.report.json_report import render_json
from kasauti.report.markdown import render_markdown
from kasauti.util import canonical_json

DETAIL_VALUE_CHARS = 300
MAX_DETAIL_CASES = 200


def safety_unchecked(head: RunResult) -> list[str]:
    """Safety cases whose head output errored on some trial, so nothing checked them."""
    errored = {(o.case_id, o.trial) for o in head.outputs if o.error is not None}
    found = {
        s.case_id for s in head.scores if s.tier == "safety" and (s.case_id, s.trial) in errored
    }
    return sorted(found)


def compare_runs(
    base: RunResult,
    head: RunResult,
    gate: GateSpec,
    *,
    extra_reasons: list[str] | None = None,
    notes: list[str] | None = None,
    head_only: bool = False,
) -> ComparisonFile:
    """``compare`` plus the unchecked safety cases and judge blocking, as ``cmp.json``.

    With ``head_only`` the base run is an empty stand-in: the error rate is head's
    own, since an empty run counts as fully errored.
    """
    cmp = compare(base, head, gate)
    update: dict[str, object] = {
        "safety_unchecked": safety_unchecked(head),
        "notes": [*(notes or []), *cmp.notes],
    }
    if head_only:
        update["error_rate"] = aggregate.error_rate(head)
    cmp = cmp.model_copy(update=update)
    return ComparisonFile(
        suite=head.manifest.suite,
        comparison=cmp,
        gate=gate,
        judge_blocking=judge_blocking(head.manifest),
        manifests={"base": base.manifest, "head": head.manifest},
        extra_reasons=list(extra_reasons or []),
    )


def decide_verdict(cmp: Comparison, gate: GateSpec, blocking: Mapping[str, bool]) -> Verdict:
    """``gate.decide``, with any unchecked safety case turning the verdict into ``error``.

    ``Comparison.safety_unchecked`` says the gate treats any entry as ``error``;
    ``decide`` does not read it yet, so this shim does (see the CONTRACT-REQUEST).
    The gate's own error reasons (an error rate over the limit) come first.
    """
    verdict = decide(cmp, gate, judge_blocking=blocking)
    if not cmp.safety_unchecked:
        return verdict
    reason = (
        f"safety: {len(cmp.safety_unchecked)} safety case(s) could not be checked because "
        f"the head output errored: {', '.join(cmp.safety_unchecked)}"
    )
    kept = verdict.reasons if verdict.status == "error" else []
    return Verdict(status="error", reasons=[*kept, reason], exit_code=EXIT_ERROR)


def verdict_of(file: ComparisonFile) -> Verdict:
    """The verdict a comparison file stands for, derived from the file alone."""
    if file.shortcut is not None:
        return Verdict(status="pass", reasons=[file.shortcut], exit_code=EXIT_OK)
    verdict = decide_verdict(file.comparison, file.gate, file.judge_blocking)
    if not file.extra_reasons:
        return verdict
    return verdict.model_copy(update={"reasons": [*verdict.reasons, *file.extra_reasons]})


def _short(value: object) -> str:
    try:
        text = value if isinstance(value, str) else canonical_json(value)
    except (TypeError, ValueError):
        text = "<not JSON>"
    if len(text) > DETAIL_VALUE_CHARS:
        return text[:DETAIL_VALUE_CHARS] + "..."
    return text


def case_details(head: RunResult, cases: list[Case] | None) -> dict[str, list[str]]:
    """Per failing head case: its input (when known), output and failed check details.

    Only for ``--show-inputs``: these lines carry case data.
    """
    inputs = {c.id: c.input for c in cases or []}
    outputs = {(o.case_id, o.trial): o for o in head.outputs}
    details: dict[str, list[str]] = {}
    for score in head.scores:
        failed = [r for r in score.results if not r.passed]
        out = outputs.get((score.case_id, score.trial))
        if not failed and (out is None or out.error is None):
            continue
        if score.case_id in details or len(details) >= MAX_DETAIL_CASES:
            continue
        lines = []
        if score.case_id in inputs:
            lines.append(f"input: {_short(inputs[score.case_id])}")
        if out is not None:
            lines.append(f"error: {out.error}" if out.error else f"output: {_short(out.output)}")
        lines += [f"{r.check}: {r.error or r.detail or 'failed'}" for r in failed]
        details[score.case_id] = lines
    return details


def render_reports(
    file: ComparisonFile, *, show_inputs: bool = False, details: dict[str, list[str]] | None = None
) -> tuple[Verdict, str, str]:
    """``(verdict, markdown, json)`` for a comparison file."""
    verdict = verdict_of(file)
    md = render_markdown(
        file.comparison,
        verdict,
        file.manifests,
        show_inputs=show_inputs,
        details=details if show_inputs else None,
    )
    return verdict, md, render_json(file.comparison, verdict, file.manifests)

"""Comparison, verdict and reports: shared by ``compare``, ``gate``, ``report`` and ``ci``."""

from __future__ import annotations

from kasauti import aggregate
from kasauti.compare import compare, judge_blocking
from kasauti.files import ComparisonFile
from kasauti.gate import decide
from kasauti.models import EXIT_OK, Case, Comparison, GateSpec, RunResult, SuiteConfig, Verdict
from kasauti.report.json_report import render_json
from kasauti.report.markdown import render_markdown
from kasauti.util import canonical_json

DETAIL_VALUE_CHARS = 300
MAX_DETAIL_CASES = 200


def compare_runs(
    base: RunResult,
    head: RunResult,
    gate: GateSpec,
    *,
    extra_reasons: list[str] | None = None,
    notes: list[str] | None = None,
    head_only: bool = False,
) -> ComparisonFile:
    """``compare`` plus judge blocking, as ``cmp.json``.

    With ``head_only`` the base run is an empty stand-in: the error rate is head's
    own, since an empty run counts as fully errored. (Shim until ``compare`` takes
    ``base=None`` for the head-only path: see the CONTRACT-REQUEST to its owner.)
    """
    cmp = compare(base, head, gate)
    update: dict[str, object] = {"notes": [*(notes or []), *cmp.notes]}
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


def shortcut_file(
    suite: SuiteConfig, base: RunResult, head: RunResult, reason: str
) -> ComparisonFile:
    """``cmp.json`` for a job that ended without running anything: a pass for ``reason``."""
    return ComparisonFile(
        suite=suite.name,
        comparison=Comparison(deltas=[], notes=[f"{reason}: no target was called"]),
        gate=suite.gate,
        manifests={"base": base.manifest, "head": head.manifest},
        shortcut=reason,
    )


def verdict_of(file: ComparisonFile) -> Verdict:
    """The verdict a comparison file stands for, derived from the file alone."""
    if file.shortcut is not None:
        return Verdict(status="pass", reasons=[file.shortcut], exit_code=EXIT_OK)
    verdict = decide(file.comparison, file.gate, judge_blocking=file.judge_blocking)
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

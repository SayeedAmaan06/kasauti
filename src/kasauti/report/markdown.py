"""Render a comparison and its verdict as one sticky GitHub PR comment.

Layout, in order: the hidden marker, the verdict and its reasons, safety
failures and unchecked safety cases, the metric table and its legend and notes,
flipped cases, added and removed ids, notes and skipped comparisons (each distinct
line once), check details (only with ``show_inputs``), and a
short manifest footer. Every string that comes from a suite goes through
:func:`kasauti.report.escape.escape_text`. The body is cut at whole lines to stay
under GitHub's comment size limit; the metric table is budgeted before the lists.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence

from kasauti.github import GITHUB_BODY_LIMIT
from kasauti.models import Comparison, RunManifest, Verdict
from kasauti.report.budget import MORE_RESERVE, Budget, bounded_lines, cost
from kasauti.report.escape import escape_prose, escape_text, marker_id
from kasauti.report.headlines import HEADLINES, SKIPPED_RULE, headline
from kasauti.report.numbers import percent
from kasauti.report.table import level_table, metric_table

__all__ = ["GITHUB_BODY_LIMIT", "HEADLINES", "marker_for", "render_markdown"]

# What the renderer aims for, leaving slack below GitHub's hard limit.
BODY_BUDGET = 64_000
# The metric table is budgeted first and may take at most this share of the body,
# so a flood of reasons or safety lines can never push it out.
TABLE_SHARE = 0.6
LIST_CAP = 50
DETAIL_LINE_CAP = 10
SHA_CHARS = 7
HASH_CHARS = 12
MODEL_CAP = 10

TRUNCATED = (
    "_Parts of this comment were cut to fit GitHub's size limit. The JSON report has everything._"
)
_DETAILS_CLOSE = ["", "</details>"]
NOT_JUDGED = (
    "**This run could not be judged**, so no change is reported and only each run's levels"
    " are shown. Why:"
)
NO_GIT = "no git repository"
UNKNOWN_SHA = "unknown"
DIRTY = "+dirty"


def marker_for(suite: str) -> str:
    """The hidden comment that identifies this suite's sticky comment.

    The readable token is lossy (``a b`` and ``a_b`` share it), so a hash of the
    exact suite name follows it and every suite gets its own comment.
    """
    return f"<!-- kasauti:report suite={marker_id(suite)} -->"


def render_markdown(
    cmp: Comparison,
    verdict: Verdict,
    manifests: dict[str, RunManifest],
    *,
    show_inputs: bool = False,
    details: dict[str, list[str]] | None = None,
) -> str:
    """Render the PR comment. ``manifests`` has keys ``"base"`` and ``"head"``.

    A run with status ``error`` could not be judged: it shows each run's levels only,
    with no change, interval, P(worse) or flipped cases that could read as findings.
    """
    base, head = manifests["base"], manifests["head"]
    top = [
        marker_for(head.suite),
        f"## Kasauti {escape_prose(headline(cmp, verdict))}",
        "",
        f"Suite **{escape_text(head.suite)}** · exit code {verdict.exit_code}"
        f" · error rate {percent(cmp.error_rate)}",
        "",
    ]
    footer = ["", _footer(base, head)]
    total = BODY_BUDGET - cost(top) - cost(footer) - cost(["", TRUNCATED])
    judged = verdict.status != "error"
    table_budget = Budget(int(total * TABLE_SHARE))
    render_table = metric_table if judged else level_table
    table = render_table(cmp.deltas, table_budget)
    budget = Budget(total - cost(table))
    budget.truncated = table_budget.truncated
    body = top + _verdict_lines(verdict, budget, judged=judged)
    body += _section("Safety failures", cmp.safety_failures, budget)
    body += _section("Safety cases not checked", cmp.safety_unchecked, budget)
    body += table + _lists_after_table(cmp, verdict, budget, judged=judged)
    if show_inputs and details:
        body += _details(details, budget)
    if budget.truncated:
        body += ["", TRUNCATED]
    text = "\n".join(body + footer) + "\n"
    if len(text) >= GITHUB_BODY_LIMIT:
        # Last line of defence should the budget arithmetic ever be wrong.
        text = "\n".join([*top, TRUNCATED, *footer]) + "\n"
    return text


def _verdict_lines(verdict: Verdict, budget: Budget, *, judged: bool) -> list[str]:
    lines = [] if judged else budget.take([NOT_JUDGED, ""])
    return lines + bounded_lines(verdict.reasons, _prose_bullet, budget, cap=LIST_CAP)


def _lists_after_table(
    cmp: Comparison, verdict: Verdict, budget: Budget, *, judged: bool
) -> list[str]:
    lines: list[str] = []
    for delta in cmp.deltas if judged else []:
        name = escape_text(delta.metric)
        lines += _section(f"{name}: flipped to fail", delta.flipped_to_fail, budget)
        lines += _section(f"{name}: flipped to pass", delta.flipped_to_pass, budget)
    lines += _section("Added cases", cmp.added, budget)
    lines += _section("Removed cases", cmp.removed, budget)
    return lines + _section("Notes", _notes(cmp, verdict), budget, render=_prose_bullet)


def _bullet(item: str) -> str:
    return f"- {escape_text(item)}"


def _prose_bullet(item: str) -> str:
    return f"- {escape_prose(item)}"


def _section(
    title: str, items: Sequence[str], budget: Budget, *, render: Callable[[str], str] = _bullet
) -> list[str]:
    """A titled bullet list; ``title`` is trusted (already escaped) text."""
    if not items:
        return []
    head = ["", f"### {title} ({len(items)})", ""]
    if not budget.fits(head, reserve=2 * MORE_RESERVE):
        budget.truncated = True
        return []
    return budget.take(head) + bounded_lines(items, render, budget, cap=LIST_CAP)


def _notes(cmp: Comparison, verdict: Verdict) -> list[str]:
    """Notes and skipped comparisons, each distinct line once, leaving out any line
    a verdict reason already says (reasons win)."""
    skipped = [
        f"{d.metric}: {SKIPPED_RULE}{d.skipped_reason}"
        for d in cmp.deltas
        if d.skipped_reason is not None
    ]
    notes: list[str] = []
    for note in [*cmp.notes, *skipped]:
        said = note in notes or any(note in reason for reason in verdict.reasons)
        if not said:
            notes.append(note)
    return notes


def _details(details: dict[str, list[str]], budget: Budget) -> list[str]:
    head = ["", f"<details><summary>Check details ({len(details)} cases)</summary>", ""]
    reserve = MORE_RESERVE + cost(_DETAILS_CLOSE)
    if not budget.fits(head, reserve=reserve + MORE_RESERVE):
        budget.truncated = True
        return []
    lines = budget.take(head)
    case_ids = sorted(details)
    for index, case_id in enumerate(case_ids):
        block = [_bullet(case_id), *_detail_lines(details[case_id])]
        over_budget = not budget.fits(block, reserve=reserve)
        if index >= LIST_CAP or over_budget:
            budget.truncated = budget.truncated or over_budget
            lines += budget.take([f"- and {len(case_ids) - index} more case(s)"])
            break
        lines += budget.take(block)
    return lines + budget.take(_DETAILS_CLOSE)


def _detail_lines(items: Sequence[str]) -> list[str]:
    lines = [f"  - {escape_text(item)}" for item in items[:DETAIL_LINE_CAP]]
    if len(items) > DETAIL_LINE_CAP:
        lines.append(f"  - and {len(items) - DETAIL_LINE_CAP} more")
    return lines


def _short(text: str, chars: int) -> str:
    return escape_text(text[:chars])


def _pair(base: str, head: str, chars: int) -> str:
    if base == head:
        return _short(head, chars)
    return f"{_short(base, chars)} / {_short(head, chars)}"


def _sha(sha: str) -> str:
    """A short sha, keeping a ``+dirty`` suffix; no sha means no git repository."""
    core = sha.removesuffix(DIRTY)
    if not core or core == UNKNOWN_SHA:
        return NO_GIT
    return _short(core, SHA_CHARS) + (DIRTY if sha.endswith(DIRTY) else "")


def _shas(base: str, head: str) -> list[str]:
    base_text, head_text = _sha(base), _sha(head)
    if base_text == head_text == NO_GIT:
        return [NO_GIT]
    return [f"base {base_text}", f"head {head_text}"]


def _footer(base: RunManifest, head: RunManifest) -> str:
    models = sorted(head.models.items())
    model_text = ", ".join(
        f"{escape_text(name, 40)}: {escape_text(model_id, 60)}"
        for name, model_id in models[:MODEL_CAP]
    )
    if len(models) > MODEL_CAP:
        model_text += f", and {len(models) - MODEL_CAP} more"
    parts = [
        *_shas(base.git_sha, head.git_sha),
        f"cases {_pair(base.cases_hash, head.cases_hash, HASH_CHARS)}",
        f"target {_pair(base.target_fingerprint, head.target_fingerprint, HASH_CHARS)}",
        f"models: {model_text or 'none'}",
        f"kasauti {escape_text(head.kasauti_version, 40)}",
    ]
    return "<sub>" + " · ".join(parts) + "</sub>"

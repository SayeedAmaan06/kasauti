"""Render a comparison and its verdict as one sticky GitHub PR comment.

Layout, in order: the hidden marker, the verdict and its reasons, safety
failures, the metric table and its notes, flipped cases, added and removed ids,
notes and skipped comparisons, check details (only with ``show_inputs``), and a
short manifest footer. Every string that comes from a suite goes through
:func:`kasauti.report.escape.escape_text`. The body is cut at whole lines to stay
under GitHub's comment size limit; the metric table is budgeted before the lists.
"""

from __future__ import annotations

from collections.abc import Sequence

from kasauti.github import GITHUB_BODY_LIMIT
from kasauti.models import Comparison, RunManifest, Verdict
from kasauti.report.budget import MORE_RESERVE, Budget, bounded_lines, cost
from kasauti.report.escape import escape_text, marker_id
from kasauti.report.headlines import HEADLINES
from kasauti.report.numbers import percent
from kasauti.report.table import metric_table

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
    """Render the PR comment. ``manifests`` has keys ``"base"`` and ``"head"``."""
    base, head = manifests["base"], manifests["head"]
    top = [
        marker_for(head.suite),
        f"## Kasauti {HEADLINES[verdict.status]}",
        "",
        f"Suite **{escape_text(head.suite)}** · exit code {verdict.exit_code}"
        f" · error rate {percent(cmp.error_rate)}",
        "",
    ]
    footer = ["", _footer(base, head)]
    total = BODY_BUDGET - cost(top) - cost(footer) - cost(["", TRUNCATED])
    table_budget = Budget(int(total * TABLE_SHARE))
    table = metric_table(cmp.deltas, table_budget)
    budget = Budget(total - cost(table))
    budget.truncated = table_budget.truncated
    body = top + bounded_lines(verdict.reasons, _bullet, budget, cap=LIST_CAP)
    body += _section("Safety failures", cmp.safety_failures, budget)
    body += table + _lists_after_table(cmp, budget)
    if show_inputs and details:
        body += _details(details, budget)
    if budget.truncated:
        body += ["", TRUNCATED]
    text = "\n".join(body + footer) + "\n"
    if len(text) >= GITHUB_BODY_LIMIT:
        # Last line of defence should the budget arithmetic ever be wrong.
        text = "\n".join([*top, TRUNCATED, *footer]) + "\n"
    return text


def _lists_after_table(cmp: Comparison, budget: Budget) -> list[str]:
    lines: list[str] = []
    for delta in cmp.deltas:
        name = escape_text(delta.metric)
        lines += _section(f"{name}: flipped to fail", delta.flipped_to_fail, budget)
        lines += _section(f"{name}: flipped to pass", delta.flipped_to_pass, budget)
    lines += _section("Added cases", cmp.added, budget)
    lines += _section("Removed cases", cmp.removed, budget)
    return lines + _section("Notes", _notes(cmp), budget)


def _bullet(item: str) -> str:
    return f"- {escape_text(item)}"


def _section(title: str, items: Sequence[str], budget: Budget) -> list[str]:
    """A titled bullet list; ``title`` is trusted (already escaped) text."""
    if not items:
        return []
    head = ["", f"### {title} ({len(items)})", ""]
    if not budget.fits(head, reserve=2 * MORE_RESERVE):
        budget.truncated = True
        return []
    return budget.take(head) + bounded_lines(items, _bullet, budget, cap=LIST_CAP)


def _notes(cmp: Comparison) -> list[str]:
    skipped = [
        f"{d.metric}: comparison skipped: {d.skipped_reason}"
        for d in cmp.deltas
        if d.skipped_reason is not None
    ]
    return [*cmp.notes, *skipped]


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


def _footer(base: RunManifest, head: RunManifest) -> str:
    models = sorted(head.models.items())
    model_text = ", ".join(
        f"{escape_text(name, 40)}: {escape_text(model_id, 60)}"
        for name, model_id in models[:MODEL_CAP]
    )
    if len(models) > MODEL_CAP:
        model_text += f", and {len(models) - MODEL_CAP} more"
    parts = [
        f"base {_short(base.git_sha, SHA_CHARS)}",
        f"head {_short(head.git_sha, SHA_CHARS)}",
        f"cases {_pair(base.cases_hash, head.cases_hash, HASH_CHARS)}",
        f"target {_pair(base.target_fingerprint, head.target_fingerprint, HASH_CHARS)}",
        f"models: {model_text or 'none'}",
        f"kasauti {escape_text(head.kasauti_version, 40)}",
    ]
    return "<sub>" + " · ".join(parts) + "</sub>"

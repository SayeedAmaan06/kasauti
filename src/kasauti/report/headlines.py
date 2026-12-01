"""The one-line verdict headlines, shared by the PR comment and the terminal summary.

Kept apart from ``markdown`` so the terminal summary does not import the GitHub client.
"""

from __future__ import annotations

from kasauti.models import Comparison, Status, Verdict

HEADLINES: dict[Status, str] = {
    "pass": "PASS: no blocking change found",
    # A warn has many causes (weak evidence of a drop, a skipped comparison, a removed
    # safety case, head-only crashes): the headline names none, the reasons say which.
    "warn": "WARN: this does not block, but read the reasons below",
    "fail": "FAIL: this change blocks the merge",
    "error": "ERROR: too many errors to judge this change",
}

# kasauti.gate writes "<metric>: comparison rule skipped: <why>" for each gated metric
# whose comparison rule was skipped; that is how the report knows the metric is gated.
SKIPPED_RULE = "comparison rule skipped: "


def headline(cmp: Comparison, verdict: Verdict) -> str:
    """The verdict headline, as raw text: the caller escapes it.

    When a gated metric's comparison was skipped, a pass or warn headline says so
    instead of claiming that no blocking change was found, and a fail headline adds it.
    """
    skipped = _skipped_gated(cmp, verdict)
    if verdict.status == "error" or not skipped:
        return HEADLINES[verdict.status]
    more = len(skipped) - 1
    detail = skipped[0] + (f" (and {more} more)" if more else "")
    if verdict.status == "fail":
        return f"{HEADLINES['fail']}; comparison skipped: {detail}"
    return f"{verdict.status.upper()}, comparison skipped: {detail}"


def _skipped_gated(cmp: Comparison, verdict: Verdict) -> list[str]:
    """``metric: reason`` for each skipped metric that the verdict shows is gated."""
    return [
        f"{d.metric}: {d.skipped_reason}"
        for d in cmp.deltas
        if d.skipped_reason is not None
        and any(r.startswith(f"{d.metric}: {SKIPPED_RULE}") for r in verdict.reasons)
    ]

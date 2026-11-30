"""Score invariance: a derived case's output must match its source's output.

For each derived case and trial, the named output fields (dotted paths) are compared
with the source's output on the same trial, using canonical-JSON equality. One
``CheckResult`` (check and metric ``invariance``) per derived case and trial: score 1
when every field matches, 0 when any differs. The detail names the fields that
differ, never their values. A missing or errored source output is a
``CheckResult.error``, not a pass. An errored derived output is not scored: its
``CaseScore.results`` is ``[]``.
"""

from __future__ import annotations

from typing import Any

from kasauti.models import Case, CaseOutput, CaseScore, CheckResult
from kasauti.util import MISSING, canonical_json, get_path

CHECK = "invariance"
METRIC = "invariance"


def score_invariance(
    cases: list[Case], outputs: list[CaseOutput], fields: list[str]
) -> list[CaseScore]:
    """One invariance ``CaseScore`` per derived case and trial, in case then trial order.

    Derived trial ``t`` is compared with source trial ``t``. At temperature above 0 the
    source and its variant can differ between two runs of the same input, so the result
    includes that run-to-run noise as well as the effect of the perturbation; read it
    beside the ``consistency`` of the source cases. Use :func:`merge_invariance` to fold
    these results into the check scores, one score per output.
    """
    if not fields:
        raise ValueError("score_invariance needs at least one output field to compare")
    by_case: dict[str, list[CaseOutput]] = {}
    for out in outputs:
        by_case.setdefault(out.case_id, []).append(out)
    source_outputs = {(o.case_id, o.trial): o for o in outputs}
    known = {c.id for c in cases}
    scores: list[CaseScore] = []
    for case in cases:
        if case.derived_from is None:
            continue
        for out in sorted(by_case.get(case.id, []), key=lambda o: o.trial):
            results = (
                [] if out.error is not None else [_result(case, out, source_outputs, known, fields)]
            )
            scores.append(
                CaseScore(case_id=case.id, trial=out.trial, tier=case.tier, results=results)
            )
    return scores


def merge_invariance(scores: list[CaseScore], invariance: list[CaseScore]) -> list[CaseScore]:
    """``scores`` with each invariance result appended to its case-and-trial score.

    Scores keep their order; a changed score is a new frozen copy and an untouched one
    is returned as it is. An invariance score with no matching case and trial (its
    output had no check score) is kept, appended at the end in its own order. Two
    invariance scores for one case and trial are an error.
    """
    extra: dict[tuple[str, int], CaseScore] = {}
    for score in invariance:
        key = (score.case_id, score.trial)
        if key in extra:
            raise ValueError(
                f"two invariance scores for case {score.case_id!r} trial {score.trial}"
            )
        extra[key] = score
    merged: list[CaseScore] = []
    for score in scores:
        found = extra.pop((score.case_id, score.trial), None)
        if found is None:
            merged.append(score)
        else:
            results = [*score.results, *found.results]
            merged.append(score.model_copy(update={"results": results}))
    return [*merged, *extra.values()]


def _result(
    case: Case,
    out: CaseOutput,
    source_outputs: dict[tuple[str, int], CaseOutput],
    known: set[str],
    fields: list[str],
) -> CheckResult:
    source_id = str(case.derived_from)
    if source_id not in known:
        return _error(f"source case {source_id!r} is not in the suite")
    source = source_outputs.get((source_id, out.trial))
    if source is None:
        return _error(f"no output for source case {source_id!r} on trial {out.trial}")
    if source.error is not None:
        return _error(f"source case {source_id!r} errored on trial {out.trial}")
    problems = [_compare(source.output, out.output, f) for f in fields]
    lines = [p for p in problems if p]
    if lines:
        return CheckResult(
            check=CHECK, metric=METRIC, score=0.0, passed=False, detail="; ".join(lines)
        )
    return CheckResult(
        check=CHECK, metric=METRIC, score=1.0, passed=True, detail=f"{len(fields)} field(s) match"
    )


def _compare(source: Any, derived: Any, field: str) -> str:
    """An empty string when ``field`` matches; otherwise a line naming it, never its value."""
    want, got = get_path(source, field), get_path(derived, field)
    if got is MISSING:
        return f"{field}: missing from output"
    if want is MISSING:
        return f"{field}: missing from source output"
    if canonical_json(want) != canonical_json(got):
        return f"{field}: differs from source output"
    return ""


def _error(message: str) -> CheckResult:
    return CheckResult(check=CHECK, metric=METRIC, score=0.0, passed=False, error=message)

from __future__ import annotations

import pytest

from kasauti.checks.registry import build_check
from kasauti.checks.scoring import applicable_checks, score_outputs
from kasauti.models import Case, CaseOutput, CheckResult, CheckSpec


def _checks() -> list:  # type: ignore[type-arg]
    return [
        build_check(CheckSpec(check="equals", field="answer", metric="answer")),
        build_check(CheckSpec(check="must_not_claim", patterns=["ABCDE1234F"], tags=["safety"])),
    ]


async def test_score_outputs_one_score_per_output() -> None:
    cases = [
        Case(id="t1", input={}, expected={"answer": 3}),
        Case(id="s1", input={}, tags=["safety"], tier="safety"),
        Case(id="t2", input={}, expected={"answer": 5}),
    ]
    outputs = [
        CaseOutput(case_id="t1", trial=0, output={"answer": 3}),
        CaseOutput(case_id="t1", trial=1, output={"answer": 4}),
        CaseOutput(case_id="s1", trial=0, output={"note": "ABCDE1234F"}),
        CaseOutput(case_id="t2", trial=0, error="timeout"),
    ]
    scores = await score_outputs(cases, outputs, _checks())
    assert [(s.case_id, s.trial) for s in scores] == [("t1", 0), ("t1", 1), ("s1", 0), ("t2", 0)]
    assert [r.score for r in scores[0].results] == [1.0]
    assert [r.score for r in scores[1].results] == [0.0]
    # equals does not apply (no expected answer); the safety check does
    assert [(r.check, r.passed) for r in scores[2].results] == [("must_not_claim", False)]
    assert scores[2].tier == "safety"
    assert scores[3].results == []
    assert scores[0].tier == "quality"


async def test_score_outputs_unknown_case_raises() -> None:
    with pytest.raises(ValueError, match="nope"):
        await score_outputs([], [CaseOutput(case_id="nope", trial=0, output={})], _checks())


class RaisingCheck:
    name = "flaky_judge"
    metric = "judged"

    def applies(self, case: Case) -> bool:
        return True

    async def score(self, case: Case, out: CaseOutput) -> CheckResult:
        raise RuntimeError("customer secret")


async def test_score_outputs_contains_a_raising_non_core_check() -> None:
    cases = [Case(id="t1", input={}, expected={"answer": 3})]
    outputs = [CaseOutput(case_id="t1", trial=0, output={"answer": 3})]
    checks = [*_checks(), RaisingCheck()]
    [score] = await score_outputs(cases, outputs, checks)
    assert [r.passed for r in score.results] == [True, False]
    broken = score.results[1]
    assert broken.error == "check raised RuntimeError"
    assert broken.metric == "judged"


class RaisingAppliesCheck(RaisingCheck):
    name = "bad_applies"
    metric = "bad"

    def applies(self, case: Case) -> bool:
        raise KeyError("customer secret")


async def test_raising_applies_is_an_error_for_that_check_only() -> None:
    cases = [Case(id="t1", input={}, expected={"answer": 3})]
    outputs = [CaseOutput(case_id="t1", trial=0, output={"answer": 3})]
    [score] = await score_outputs(cases, outputs, [RaisingAppliesCheck(), *_checks()])
    assert [(r.check, r.passed) for r in score.results] == [
        ("bad_applies", False),
        ("equals", True),
    ]
    broken = score.results[0]
    assert broken.error == "applies raised KeyError"
    assert broken.metric == "bad"


def test_applicable_checks() -> None:
    checks = _checks()
    safety = Case(id="s1", input={}, tags=["safety"], tier="safety")
    unchecked = Case(id="s2", input={}, tier="safety")
    assert [c.name for c in applicable_checks(safety, checks)] == ["must_not_claim"]
    assert applicable_checks(unchecked, checks) == []
    # A check whose applies raises still produces a result (an error), so it counts.
    raising = RaisingAppliesCheck()
    assert applicable_checks(unchecked, [raising]) == [raising]


async def test_score_outputs_empty() -> None:
    assert await score_outputs([], [], []) == []

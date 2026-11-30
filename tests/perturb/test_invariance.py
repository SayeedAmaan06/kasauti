"""score_invariance(): derived output against its source's output on the same trial."""

from __future__ import annotations

from typing import Any

import pytest

from kasauti.models import Case, CaseOutput, CaseScore, CheckResult
from kasauti.perturb.invariance import merge_invariance, score_invariance

SRC = Case(id="c1", input={"t": "x"})
DER = Case(id="c1~typos", input={"t": "y"}, derived_from="c1", cluster="c1", tier="safety")


def _out(case_id: str, output: Any, trial: int = 0, error: str | None = None) -> CaseOutput:
    return CaseOutput(case_id=case_id, trial=trial, output=output, error=error)


def test_score_invariance_scores_zero_when_a_named_field_differs_and_names_it() -> None:
    outputs = [
        _out("c1", {"total": 500, "vendor": {"name": "Secret Traders"}}),
        _out("c1~typos", {"total": 500, "vendor": {"name": "Secret Tradres"}}),
    ]
    [score] = score_invariance([SRC, DER], outputs, ["total", "vendor.name"])
    [result] = score.results
    assert (score.case_id, score.trial, score.tier) == ("c1~typos", 0, "safety")
    assert (result.check, result.metric) == ("invariance", "invariance")
    assert result.score == 0
    assert not result.passed
    assert "vendor.name" in result.detail
    assert "Secret" not in result.detail
    assert "total" not in result.detail.replace("vendor.name", "")
    assert result.error is None


def test_equal_fields_score_one_with_canonical_json_equality() -> None:
    outputs = [
        _out("c1", {"a": {"x": 1, "y": [1, 2]}, "noise": 1}),
        _out("c1~typos", {"a": {"y": [1, 2], "x": 1}, "noise": 2}),
    ]
    [score] = score_invariance([SRC, DER], outputs, ["a"])
    assert score.results[0].score == 1
    assert score.results[0].passed


def test_one_result_per_derived_case_and_trial_against_the_same_trial() -> None:
    outputs = [
        _out("c1", {"v": 1}, trial=0),
        _out("c1", {"v": 2}, trial=1),
        _out("c1~typos", {"v": 1}, trial=0),
        _out("c1~typos", {"v": 1}, trial=1),
    ]
    scores = score_invariance([SRC, DER], outputs, ["v"])
    assert [(s.case_id, s.trial, s.results[0].score) for s in scores] == [
        ("c1~typos", 0, 1.0),
        ("c1~typos", 1, 0.0),
    ]


def test_missing_field_scores_zero_with_a_detail() -> None:
    outputs = [_out("c1", {"v": 1}), _out("c1~typos", {"w": 1})]
    [score] = score_invariance([SRC, DER], outputs, ["v"])
    assert score.results[0].score == 0
    assert "v" in score.results[0].detail


@pytest.mark.parametrize(
    "source_outputs",
    [[], [_out("c1", None, error="timeout")], [_out("c1", {"v": 1}, trial=5)]],
)
def test_missing_or_errored_source_output_is_an_error_not_a_pass(
    source_outputs: list[CaseOutput],
) -> None:
    outputs = [*source_outputs, _out("c1~typos", {"v": 1})]
    [score] = score_invariance([SRC, DER], outputs, ["v"])
    [result] = score.results
    assert result.error
    assert not result.passed
    assert result.score == 0


def test_unknown_source_case_is_an_error() -> None:
    orphan = DER.model_copy(update={"derived_from": "gone"})
    [score] = score_invariance([orphan], [_out("c1~typos", {"v": 1})], ["v"])
    assert score.results[0].error


def test_errored_derived_output_is_not_scored() -> None:
    outputs = [_out("c1", {"v": 1}), _out("c1~typos", None, error="boom")]
    [score] = score_invariance([SRC, DER], outputs, ["v"])
    assert score.results == []


def test_source_cases_and_unrun_derived_cases_produce_nothing() -> None:
    assert score_invariance([SRC, DER], [_out("c1", {"v": 1})], ["v"]) == []


def _score(case_id: str, trial: int, *checks: str) -> CaseScore:
    results = [CheckResult(check=c, metric=c, score=1.0, passed=True) for c in checks]
    return CaseScore(case_id=case_id, trial=trial, tier="quality", results=results)


def test_merge_invariance_appends_to_the_matching_case_and_trial() -> None:
    scores = [
        _score("c1", 0, "exact"),
        _score("c1~typos", 0, "exact"),
        _score("c1~typos", 1),
        _score("c2", 0, "exact"),
    ]
    invariance = [_score("c1~typos", 1, "invariance"), _score("c1~typos", 0, "invariance")]
    before = [s.model_dump() for s in scores]
    merged = merge_invariance(scores, invariance)
    assert [(s.case_id, s.trial) for s in merged] == [(s.case_id, s.trial) for s in scores]
    assert [[r.check for r in s.results] for s in merged] == [
        ["exact"],
        ["exact", "invariance"],
        ["invariance"],
        ["exact"],
    ]
    assert [s.model_dump() for s in scores] == before
    assert merged[0] is scores[0]


def test_merge_invariance_keeps_an_unmatched_result_as_its_own_score() -> None:
    lone = _score("c9~typos", 0, "invariance")
    merged = merge_invariance([_score("c1", 0, "exact")], [lone])
    assert [(s.case_id, s.trial) for s in merged] == [("c1", 0), ("c9~typos", 0)]
    assert merged[1].results == lone.results


def test_merge_invariance_refuses_two_results_for_one_case_and_trial() -> None:
    twice = [_score("c1~typos", 0, "invariance"), _score("c1~typos", 0, "invariance")]
    with pytest.raises(ValueError, match="c1~typos"):
        merge_invariance([_score("c1~typos", 0)], twice)


def test_score_invariance_documents_trial_pairing_and_noise() -> None:
    doc = " ".join((score_invariance.__doc__ or "").split())
    assert "trial" in doc
    assert "temperature" in doc


def test_fields_are_required() -> None:
    with pytest.raises(ValueError, match="field"):
        score_invariance([SRC, DER], [], [])

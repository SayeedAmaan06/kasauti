"""The generation pack: length_within, must_include, plant_claim and the rubric file."""

from __future__ import annotations

import random
from typing import Any

import pytest

from kasauti.checks.registry import build_check
from kasauti.config import load_config
from kasauti.judge.rubric import load_rubric
from kasauti.models import Case, CaseOutput, CheckSpec
from kasauti.packs.generation.mutators import CLAIMS, PlantClaim
from kasauti.packs.generation.pack import PACK


def _out(output: Any) -> CaseOutput:
    return CaseOutput(case_id="c1", trial=0, output=output)


async def _score(spec: dict[str, Any], output: Any) -> Any:
    check = build_check(CheckSpec.model_validate(spec), extra=PACK.checks())
    return await check.score(Case(id="c1", input={}), _out(output))


async def test_length_within_words() -> None:
    spec = {"check": "length_within", "field": "text", "min_words": 2, "max_words": 4}
    assert (await _score(spec, {"text": "one two three"})).passed
    short = await _score(spec, {"text": "one"})
    assert not short.passed
    assert "1 words" in short.detail
    assert not (await _score(spec, {"text": "a b c d e"})).passed


async def test_length_within_chars_on_whole_string_output() -> None:
    spec = {"check": "length_within", "max_chars": 5}
    assert (await _score(spec, "hello")).passed
    assert not (await _score(spec, "hello!")).passed


async def test_length_within_non_string_uses_json_text() -> None:
    spec = {"check": "length_within", "max_chars": 8}
    assert (await _score(spec, {"a": 1})).passed


@pytest.mark.parametrize(
    "params",
    [
        {},
        {"max_words": -1},
        {"min_chars": "3"},
        {"min_words": 5, "max_words": 2},
        {"max_chars": True},
    ],
)
def test_length_within_rejects_bad_params(params: dict[str, Any]) -> None:
    with pytest.raises(ValueError, match="length_within"):
        build_check(CheckSpec(check="length_within", params=params), extra=PACK.checks())


async def test_must_include_scores_the_share_found() -> None:
    spec = {"check": "must_include", "field": "text", "patterns": ["refund", r"\border\b"]}
    full = await _score(spec, {"text": "Your refund for order 12 is on its way."})
    assert full.passed
    half = await _score(spec, {"text": "Your refund is on its way."})
    assert half.score == 0.5
    assert not half.passed
    assert "order" in half.detail


async def test_must_include_ignore_case() -> None:
    spec = {"check": "must_include", "patterns": ["REFUND"], "ignore_case": True}
    assert (await _score(spec, "a refund")).passed


def test_must_include_needs_patterns() -> None:
    with pytest.raises(ValueError, match="patterns"):
        build_check(CheckSpec(check="must_include"), extra=PACK.checks())


def test_must_include_rejects_non_bool_ignore_case() -> None:
    params = {"patterns": ["x"], "ignore_case": "false"}
    with pytest.raises(ValueError, match="ignore_case"):
        build_check(CheckSpec(check="must_include", params=params), extra=PACK.checks())


def test_plant_claim_appends_an_unsupported_claim_to_the_field() -> None:
    out = _out({"text": "Thanks for writing.", "id": 1})
    mutated = PlantClaim().apply(out, random.Random(0))
    assert mutated.output["text"].startswith("Thanks for writing. ")
    assert any(claim in mutated.output["text"] for claim in CLAIMS)
    assert mutated.output["id"] == 1
    assert out.output["text"] == "Thanks for writing."


def test_plant_claim_on_string_output_and_missing_field() -> None:
    mutated = PlantClaim().apply(_out("Hello."), random.Random(0))
    assert mutated.output != "Hello."
    unchanged = _out({"other": 1})
    assert PlantClaim().apply(unchanged, random.Random(0)) == unchanged


async def test_template_must_not_claim_catches_every_planted_claim() -> None:
    config = load_config(PACK.template() / "kasauti.yaml")
    specs = [s for s in config.suites[0].checks if s.check == "must_not_claim"]
    assert specs, "the template must use must_not_claim"
    check = build_check(specs[0])
    for claim in CLAIMS:
        result = await check.score(Case(id="c1", input={}), _out({"text": f"Hi. {claim}"}))
        assert not result.passed, claim


def test_template_rubric_is_a_valid_judge_rubric() -> None:
    rubric = load_rubric(PACK.template() / "rubric.yaml")
    assert len(rubric.criteria) >= 2


async def _score_expected(spec: dict[str, Any], expected: Any, output: Any) -> Any:
    check = build_check(CheckSpec.model_validate(spec), extra=PACK.checks())
    case = Case(id="c1", input={}, expected=expected)
    assert check.applies(case)
    return await check.score(case, _out(output))


INCLUDES = {"check": "includes_expected", "field": "text"}


async def test_includes_expected_passes_when_every_phrase_appears() -> None:
    expected = {"text": ["Rs 450", "5 to 7  working days"]}
    output = {"text": "Your refund of rs 450 lands in 5 to 7 working days."}
    assert (await _score_expected(INCLUDES, expected, output)).passed


async def test_includes_expected_scores_the_share_found_without_quoting_phrases() -> None:
    expected = {"text": ["Rs 450", "SECRET-PHRASE"]}
    result = await _score_expected(INCLUDES, expected, {"text": "Refund of Rs 450."})
    assert not result.passed
    assert result.score == 0.5
    assert "1 of 2" in result.detail
    assert "SECRET" not in result.detail


async def test_includes_expected_takes_a_single_string() -> None:
    result = await _score_expected(INCLUDES, {"text": "Orders page"}, {"text": "no"})
    assert not result.passed


async def test_includes_expected_without_an_expected_field_does_not_apply() -> None:
    check = build_check(CheckSpec.model_validate(INCLUDES), extra=PACK.checks())
    assert not check.applies(Case(id="c1", input={}, expected={"other": "x"}))


@pytest.mark.parametrize("expected", [{"text": []}, {"text": [3]}, {"text": 3}])
async def test_includes_expected_errors_on_a_malformed_expected_value(expected: Any) -> None:
    result = await _score_expected(INCLUDES, expected, {"text": "anything"})
    assert result.error is not None
    assert not result.passed


def test_pack_surface() -> None:
    assert set(PACK.checks()) == {"length_within", "must_include", "includes_expected"}
    assert "plant_claim" in PACK.mutators()
    op = PACK.perturbations()["polite_prefix"]
    derived = op.apply(Case(id="c1", input={"prompt": "Write a reply"}), random.Random(0))
    assert derived is not None
    assert derived.input["prompt"].endswith("Write a reply")

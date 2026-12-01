"""The classification pack: label_in_set, per-class accuracy, label swap."""

from __future__ import annotations

import random
from typing import Any

import pytest

from kasauti.checks.registry import build_check
from kasauti.models import Case, CaseOutput, CheckSpec
from kasauti.packs.classification.checks import ClassAccuracy, per_class_accuracy
from kasauti.packs.classification.mutators import LabelSwap
from kasauti.packs.classification.pack import PACK

LABELS = ["billing", "bug", "other"]


def _out(output: Any, case_id: str = "c1", error: str | None = None) -> CaseOutput:
    return CaseOutput(case_id=case_id, trial=0, output=output, error=error)


async def _score(spec: dict[str, Any], output: Any) -> Any:
    check = build_check(CheckSpec.model_validate(spec), extra=PACK.checks())
    return await check.score(Case(id="c1", input={}), _out(output))


async def test_label_in_set_passes_known_label() -> None:
    spec = {"check": "label_in_set", "field": "label", "labels": LABELS}
    assert (await _score(spec, {"label": "bug"})).passed


async def test_label_in_set_fails_unknown_label() -> None:
    spec = {"check": "label_in_set", "field": "label", "labels": LABELS}
    result = await _score(spec, {"label": "refund"})
    assert not result.passed
    assert "not one of" in result.detail
    assert "refund" not in result.detail


async def test_label_in_set_ignore_case() -> None:
    spec = {"check": "label_in_set", "field": "label", "labels": LABELS}
    assert not (await _score(spec, {"label": "Bug"})).passed
    assert (await _score({**spec, "ignore_case": True}, {"label": " Bug "})).passed


async def test_label_in_set_non_string_fails() -> None:
    spec = {"check": "label_in_set", "field": "label", "labels": LABELS}
    result = await _score(spec, {"label": 3})
    assert not result.passed
    assert "not a string" in result.detail


@pytest.mark.parametrize("labels", [None, [], "bug", [1, 2]])
def test_label_in_set_needs_a_list_of_labels(labels: Any) -> None:
    params = {} if labels is None else {"labels": labels}
    with pytest.raises(ValueError, match="labels"):
        build_check(CheckSpec(check="label_in_set", params=params), extra=PACK.checks())


def test_per_class_accuracy_groups_by_expected_label() -> None:
    cases = [
        Case(id="a", input={}, expected={"label": "bug"}),
        Case(id="b", input={}, expected={"label": "bug"}),
        Case(id="c", input={}, expected={"label": "billing"}),
        Case(id="d", input={}),  # no expected label: skipped
        Case(id="e", input={}, expected={"label": "other"}),
    ]
    outputs = [
        _out({"label": "bug"}, "a"),
        _out({"label": "billing"}, "b"),
        _out({"label": "Billing"}, "c"),
        _out({"label": "bug"}, "d"),
        _out(None, "e", error="boom"),  # errored: skipped
        _out({}, "a"),  # second trial missing the field: wrong
    ]
    result = per_class_accuracy(cases, outputs, field="label")
    assert result == {
        "bug": ClassAccuracy(label="bug", correct=1, total=3),
        "billing": ClassAccuracy(label="billing", correct=1, total=1),
    }
    assert result["bug"].accuracy == pytest.approx(1 / 3)


def test_per_class_accuracy_rejects_unknown_case_ids() -> None:
    with pytest.raises(ValueError, match="unknown case"):
        per_class_accuracy([], [_out({"label": "x"}, "zz")])


def test_class_accuracy_of_empty_class_is_zero() -> None:
    assert ClassAccuracy(label="x", correct=0, total=0).accuracy == 0.0


def test_label_swap_picks_another_known_label() -> None:
    out = _out({"label": "bug", "confidence": 0.9})
    mutated = LabelSwap(labels=LABELS).apply(out, random.Random(0))
    assert mutated.output["label"] in {"billing", "other"}
    assert mutated.output["confidence"] == 0.9
    assert out.output["label"] == "bug"


def test_label_swap_without_labels_uses_a_marker() -> None:
    mutated = LabelSwap().apply(_out({"label": "bug"}), random.Random(0))
    assert mutated.output["label"] == "bug__swapped"


def test_label_swap_on_bare_string_output() -> None:
    mutated = LabelSwap(field=None, labels=LABELS).apply(_out("other"), random.Random(1))
    assert mutated.output in {"billing", "bug"}


def test_label_swap_leaves_output_without_label_unchanged() -> None:
    out = _out({"text": "x"})
    assert LabelSwap().apply(out, random.Random(0)) == out


def test_pack_has_ticket_greeting_perturbation() -> None:
    op = PACK.perturbations()["ticket_greeting"]
    case = Case(id="c1", input={"text": "My invoice is wrong", "id": "T-1"})
    derived = op.apply(case, random.Random(0))
    assert derived is not None
    assert derived.input["text"].endswith("My invoice is wrong")
    assert derived.input["text"] != "My invoice is wrong"
    assert derived.input["id"] == "T-1"
    assert op.apply(Case(id="c2", input={"id": "T-1"}), random.Random(0)) is None


def test_pack_surface() -> None:
    assert set(PACK.checks()) == {"label_in_set"}
    assert "label_swap" in PACK.mutators()
    assert (PACK.template() / "kasauti.yaml").is_file()


def test_per_class_accuracy_error_names_ids_but_no_input_or_output_value() -> None:
    case = Case(id="known", input={"text": "SECRET-INPUT"}, expected={"label": "bug"})
    stray = _out({"label": "SECRET-OUTPUT"}, "stray-id")
    with pytest.raises(ValueError, match="unknown case") as info:
        per_class_accuracy([case], [_out({"label": "SECRET-LABEL"}, "known"), stray])
    message = str(info.value)
    assert "stray-id" in message
    assert "SECRET" not in message

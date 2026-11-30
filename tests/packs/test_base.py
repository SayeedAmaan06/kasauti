"""Shared pack building blocks."""

from __future__ import annotations

import random

import pytest

from kasauti.models import Case, CaseOutput
from kasauti.packs.base import AddSentence, checks_by_name, with_field
from kasauti.packs.extraction.checks import GstinValid


def test_checks_by_name_refuses_two_classes_with_one_name() -> None:
    with pytest.raises(ValueError, match="gstin_valid"):
        checks_by_name(GstinValid, GstinValid)


def test_add_sentence_needs_sentences_and_prose() -> None:
    with pytest.raises(ValueError, match="sentence"):
        AddSentence("x", (), position="prefix")
    op = AddSentence("x", ("Hi.",), position="suffix")
    assert op.apply(Case(id="c", input={"n": 1, "code": "AB12"}), random.Random(0)) is None


def test_with_field_leaves_non_dict_paths_alone() -> None:
    out = CaseOutput(case_id="c", trial=0, output={"a": [{"b": "x"}]})
    assert with_field(out, "a.0.b", str.upper) == out
    assert with_field(out, "missing", str.upper) == out

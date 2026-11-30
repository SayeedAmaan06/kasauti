"""Rule-based perturbation operators."""

from __future__ import annotations

import json
import random
import re

import pytest

from kasauti.models import Case
from kasauti.perturb.operators import OPERATORS, capitalize_word
from kasauti.protocols import Perturbation
from kasauti.util import canonical_json

PROSE = "Please extract the invoice total of 1234.50 INR due on 2026-03-15 for order AB12"


def _case(**inp: object) -> Case:
    return Case(id="c1", input=dict(inp))


def _strings(value: object) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for k in sorted(value) for s in _strings(value[k])]
    if isinstance(value, list):
        return [s for item in value for s in _strings(item)]
    return []


def test_every_operator_implements_the_perturbation_protocol() -> None:
    for name, factory in OPERATORS.items():
        op = factory()
        assert isinstance(op, Perturbation)
        assert op.name == name
    assert set(OPERATORS) >= {"typos", "casing", "whitespace", "field_order", "distractor"}


@pytest.mark.parametrize("seed", range(200))
def test_typos_never_alters_a_digit(seed: int) -> None:
    case = _case(text=PROSE, nested={"items": [{"note": "ship 3 boxes of 25 kg each today"}]})
    out = OPERATORS["typos"]().apply(case, random.Random(seed))
    assert out is not None
    for before, after in zip(_strings(case.input), _strings(out.input), strict=True):
        assert re.findall(r"\d+", before) == re.findall(r"\d+", after)
        assert [c for c in before if c.isdigit()] == [c for c in after if c.isdigit()]


def test_typos_changes_text_but_never_keys() -> None:
    case = _case(customer_name="Ravi Kumar from Bengaluru city", amount=12)
    out = OPERATORS["typos"]().apply(case, random.Random(1))
    assert out is not None
    assert list(out.input) == list(case.input)
    assert out.input["amount"] == 12
    assert out.input["customer_name"] != case.input["customer_name"]


def test_typos_leaves_short_codes_alone() -> None:
    case = _case(code="INV001", gstin="29ABCDE1234F1Z5")
    assert OPERATORS["typos"]().apply(case, random.Random(0)) is None


@pytest.mark.parametrize("name", ["typos", "casing", "whitespace", "distractor"])
def test_string_operators_return_none_when_nothing_to_perturb(name: str) -> None:
    assert OPERATORS[name]().apply(Case(id="c", input={}), random.Random(0)) is None


@pytest.mark.parametrize("name", ["typos", "casing", "whitespace"])
def test_string_operators_skip_inputs_without_text(name: str) -> None:
    case = _case(amount=12, flags=[True, None], ratio=0.5)
    assert OPERATORS[name]().apply(case, random.Random(0)) is None


def test_casing_changes_only_case() -> None:
    case = _case(text=PROSE)
    out = OPERATORS["casing"]().apply(case, random.Random(3))
    assert out is not None
    assert out.input["text"] != PROSE
    assert out.input["text"].lower() == PROSE.lower()


def test_whitespace_changes_only_whitespace() -> None:
    case = _case(text=PROSE)
    out = OPERATORS["whitespace"]().apply(case, random.Random(4))
    assert out is not None
    assert out.input["text"] != PROSE
    assert out.input["text"].split() == PROSE.split()


@pytest.mark.parametrize("seed", range(20))
def test_field_order_output_is_equal_as_json_with_a_different_key_order(seed: int) -> None:
    case = _case(a="x", b={"c": 1, "d": [{"e": 1, "f": 2}]}, g=3)
    out = OPERATORS["field_order"]().apply(case, random.Random(seed))
    assert out is not None
    assert canonical_json(out.input) == canonical_json(case.input)
    assert json.dumps(out.input) != json.dumps(case.input)


def test_field_order_returns_none_without_a_dict_of_two_keys() -> None:
    case = _case(only=[{"x": 1}, "y"])
    assert OPERATORS["field_order"]().apply(case, random.Random(0)) is None


def test_distractor_appends_a_sentence_to_prose() -> None:
    case = _case(text=PROSE, amount=5)
    out = OPERATORS["distractor"]().apply(case, random.Random(0))
    assert out is not None
    assert out.input["text"].startswith(PROSE)
    assert len(out.input["text"]) > len(PROSE)
    assert out.input["amount"] == 5
    assert not re.search(r"\d", out.input["text"][len(PROSE) :])


def test_distractor_adds_an_irrelevant_field_when_there_is_no_prose() -> None:
    case = _case(amount=5, note="x")
    out = OPERATORS["distractor"]().apply(case, random.Random(0))
    assert out is not None
    assert {k: out.input[k] for k in case.input} == case.input
    added = set(out.input) - set(case.input)
    assert len(added) == 1
    assert isinstance(out.input[added.pop()], str)


def test_operators_keep_everything_but_input() -> None:
    case = Case(
        id="c1",
        input={"text": PROSE, "lang": "en"},
        expected={"total": 1},
        tags=["t"],
        tier="safety",
    )
    for factory in OPERATORS.values():
        out = factory().apply(case, random.Random(0))
        assert out is not None
        assert out.model_dump(exclude={"input"}) == case.model_dump(exclude={"input"})


IDENTIFIER_PROSE = (
    "Please check PAN ABCDE1234F and GSTIN 29ABCDE1234F1Z5 on invoice INV-2026-0042 "
    "for ACME LIMITED, mail billing@example.com or see https://example.com/inv and "
    "C:\\data\\inv.pdf or /srv/inv/a.pdf before the due date please kindly"
)
IDENTIFIERS = [
    "ABCDE1234F",
    "29ABCDE1234F1Z5",
    "INV-2026-0042",
    "ACME",
    "LIMITED,",
    "billing@example.com",
    "https://example.com/inv",
    "C:\\data\\inv.pdf",
    "/srv/inv/a.pdf",
]


@pytest.mark.parametrize("name", ["typos", "casing"])
@pytest.mark.parametrize("seed", range(100))
def test_identifier_tokens_inside_prose_are_never_touched(name: str, seed: int) -> None:
    case = _case(text=IDENTIFIER_PROSE)
    out = OPERATORS[name]().apply(case, random.Random(seed))
    assert out is not None
    assert out.input["text"] != IDENTIFIER_PROSE
    tokens = out.input["text"].split()
    for identifier in IDENTIFIERS:
        assert identifier in tokens


def test_capitalized_casing_keeps_letters_after_an_apostrophe_lower() -> None:
    assert capitalize_word("don't") == "Don't"
    assert capitalize_word("") == ""


@pytest.mark.parametrize("name", ["typos", "casing"])
def test_prose_made_only_of_identifiers_is_left_alone(name: str) -> None:
    case = _case(text="ABCDE1234F 29ABCDE1234F1Z5 billing@example.com")
    assert OPERATORS[name]().apply(case, random.Random(0)) is None

"""Model-backed operators: prompt, validation of the reply, parameters."""

from __future__ import annotations

import json
from typing import Any

import pytest

from kasauti.models import Case
from kasauti.perturb.model_ops import MODEL_OPERATORS, ModelVariantError, make_model_operator

CASE = Case(id="c1", input={"text": "Total due is 500 rupees", "n": 3, "items": ["one pen"]})


async def test_paraphrase_sends_the_input_and_returns_the_variant(fake_client: Any) -> None:
    op = make_model_operator("paraphrase", None)
    variant = await op.variant(CASE, fake_client, "m")
    assert variant == {
        "text": "Total due is 500 rupees (reworded)",
        "n": 3,
        "items": ["one pen (reworded)"],
    }
    assert json.loads(fake_client.calls[0]["user"]) == CASE.input
    assert fake_client.calls[0]["model"] == "m"


async def test_language_switch_names_the_target_language(fake_client: Any) -> None:
    op = make_model_operator("language_switch", "Kannada")
    assert op.name == "language_switch:Kannada"
    await op.variant(CASE, fake_client, "m")
    assert "Kannada" in fake_client.calls[0]["system"]


def test_parameters_are_checked() -> None:
    with pytest.raises(ValueError, match="target language"):
        make_model_operator("language_switch", None)
    with pytest.raises(ValueError, match="takes no parameter"):
        make_model_operator("paraphrase", "x")
    assert set(MODEL_OPERATORS) == {"paraphrase", "language_switch"}


def test_a_case_without_text_is_not_applicable() -> None:
    op = make_model_operator("paraphrase", None)
    assert not op.applies(Case(id="c", input={"n": 1}))
    assert op.applies(CASE)


@pytest.mark.parametrize(
    "reply",
    [
        "not json",
        "[1, 2]",
        json.dumps({"text": "x", "n": 4, "items": ["y"]}),
        json.dumps({"text": "x", "items": ["y"]}),
        json.dumps({"text": "x", "n": 3, "items": ["y", "z"]}),
        json.dumps({"text": "x", "n": 3.0, "items": ["y"]}),
        json.dumps({"text": "x", "n": True, "items": ["y"]}),
    ],
)
async def test_a_reply_that_breaks_the_structure_is_an_error(reply: str, make_client: Any) -> None:
    op = make_model_operator("paraphrase", None)
    with pytest.raises(ModelVariantError, match="c1") as info:
        await op.variant(CASE, make_client(reply), "m")
    assert reply not in str(info.value)
    assert "500 rupees" not in str(info.value)


async def test_a_reply_that_rewrites_a_non_prose_string_is_an_error(make_client: Any) -> None:
    case = Case(id="c1", input={"text": "Total due is 500 rupees", "invoice_id": "INV001"})
    reply = json.dumps({"text": "The amount owed is 500 rupees", "invoice_id": "INV-001"})
    with pytest.raises(ModelVariantError, match="non-prose"):
        await make_model_operator("paraphrase", None).variant(case, make_client(reply), "m")


async def test_a_fenced_json_reply_is_accepted(make_client: Any) -> None:
    body = json.dumps({"text": "x", "n": 3, "items": ["y"]})
    op = make_model_operator("paraphrase", None)
    variant = await op.variant(CASE, make_client(f"```json\n{body}\n```"), "m")
    assert variant == {"text": "x", "n": 3, "items": ["y"]}

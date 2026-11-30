"""generate(): derived cases, seeding and model-backed variants with a replay cache."""

from __future__ import annotations

import random
from pathlib import Path
from typing import Any

import pytest

from kasauti.models import Case
from kasauti.perturb.generate import generate
from kasauti.perturb.variant_cache import VariantCacheMiss

TEXT = "Please extract the total of 1234.50 INR from this invoice for the shop"
RULE_OPS = ["typos", "casing", "whitespace", "field_order", "distractor"]


def _cases() -> list[Case]:
    return [
        Case(
            id="c1",
            input={"text": TEXT, "meta": {"lang": "en", "pages": 2}},
            expected={"total": 1234.5},
            tags=["invoice"],
            tier="safety",
            split="holdout",
        ),
        Case(id="c2", input={"b": "short note for the team", "a": 1}, cluster="k"),
    ]


async def test_same_seed_gives_the_same_cases() -> None:
    first = await generate(_cases(), RULE_OPS, seed=7)
    second = await generate(_cases(), RULE_OPS, seed=7)
    assert [c.model_dump() for c in first] == [c.model_dump() for c in second]
    other = await generate(_cases(), RULE_OPS, seed=8)
    assert [c.model_dump() for c in first] != [c.model_dump() for c in other]


async def test_same_seed_gives_the_same_cases_regardless_of_dict_ordering() -> None:
    forward = Case(id="c", input={"x": TEXT, "y": "another longer sentence here", "z": 1})
    backward = Case(id="c", input={"z": 1, "y": "another longer sentence here", "x": TEXT})
    ops = ["typos", "casing", "whitespace", "distractor"]
    a = await generate([forward], ops, seed=3)
    b = await generate([backward], ops, seed=3)
    assert [sorted(c.input.items()) for c in a] == [sorted(c.input.items()) for c in b]
    shuffled = await generate(list(reversed(_cases())), RULE_OPS, seed=3)
    straight = await generate(_cases(), RULE_OPS, seed=3)
    assert sorted(c.model_dump_json() for c in shuffled) == sorted(
        c.model_dump_json() for c in straight
    )


async def test_derived_case_has_id_source_tilde_op_and_derived_from_set() -> None:
    derived = await generate(_cases(), ["typos"], seed=0)
    by_id = {c.id: c for c in derived}
    assert set(by_id) == {"c1~typos", "c2~typos"}
    one = by_id["c1~typos"]
    assert one.derived_from == "c1"
    assert one.expected == {}
    assert (one.tier, one.split, one.tags) == ("safety", "holdout", ["invoice"])
    assert one.cluster == "c1"
    assert by_id["c2~typos"].cluster == "k"


async def test_rule_based_operators_make_zero_model_calls(fake_client: Any) -> None:
    derived = await generate(_cases(), RULE_OPS, seed=1, client=fake_client, model="m")
    assert fake_client.calls == []
    assert len(derived) == 2 * len(RULE_OPS)


async def test_inapplicable_operators_are_skipped() -> None:
    cases = [Case(id="n", input={"amount": 4})]
    assert await generate(cases, ["typos", "field_order"], seed=0) == []


async def test_unknown_or_duplicate_ops_are_errors() -> None:
    with pytest.raises(ValueError, match="unknown perturbation"):
        await generate(_cases(), ["nope"], seed=0)
    with pytest.raises(ValueError, match="more than once"):
        await generate(_cases(), ["typos", "typos"], seed=0)
    with pytest.raises(ValueError, match="takes no parameter"):
        await generate(_cases(), ["typos:x"], seed=0)


class _Upper:
    name = "upper"

    def apply(self, case: Case, rng: random.Random) -> Case | None:
        return case.model_copy(update={"input": {"text": "UPPER"}})


async def test_extra_operators_from_packs_are_used() -> None:
    derived = await generate(_cases(), ["upper"], seed=0, extra={"upper": _Upper()})
    assert [c.id for c in derived] == ["c1~upper", "c2~upper"]
    assert derived[0].input == {"text": "UPPER"}


async def test_extra_operators_whose_names_clash_are_an_error() -> None:
    with pytest.raises(ValueError, match="share a name"):
        await generate(_cases(), ["typos", "alias"], seed=0, extra={"alias": _Named("typos")})


class _Named:
    def __init__(self, name: str) -> None:
        self.name = name

    def apply(self, case: Case, rng: random.Random) -> Case | None:
        return case


async def test_model_backed_variants_are_cached_and_replay_with_no_key(
    tmp_path: Path, fake_client: Any
) -> None:
    cache = tmp_path / "variants.jsonl"
    ops = ["paraphrase", "language_switch:hi"]
    live = await generate(_cases(), ops, seed=0, client=fake_client, model="m1", cache_path=cache)
    assert len(fake_client.calls) == 4
    assert {c.id for c in live} == {
        "c1~paraphrase",
        "c2~paraphrase",
        "c1~language_switch:hi",
        "c2~language_switch:hi",
    }
    assert "hi" in fake_client.calls[2]["system"]

    replay = await generate(_cases(), ops, seed=99, client=None, model="m1", cache_path=cache)
    assert [c.model_dump() for c in replay] == [c.model_dump() for c in live]

    again = await generate(_cases(), ops, seed=0, client=fake_client, model="m1", cache_path=cache)
    assert len(fake_client.calls) == 4
    assert [c.model_dump() for c in again] == [c.model_dump() for c in live]


async def test_cache_miss_without_a_client_is_a_clear_error(tmp_path: Path) -> None:
    cache = tmp_path / "variants.jsonl"
    with pytest.raises(VariantCacheMiss, match="c1") as info:
        await generate(_cases(), ["paraphrase"], seed=0, model="m1", cache_path=cache)
    assert TEXT not in str(info.value)
    with pytest.raises(VariantCacheMiss):
        await generate(_cases(), ["paraphrase"], seed=0, model="m1")


async def test_cache_is_keyed_by_model(tmp_path: Path, fake_client: Any) -> None:
    cache = tmp_path / "variants.jsonl"
    await generate(
        _cases(), ["paraphrase"], seed=0, client=fake_client, model="m1", cache_path=cache
    )
    with pytest.raises(VariantCacheMiss):
        await generate(_cases(), ["paraphrase"], seed=0, model="m2", cache_path=cache)


async def test_model_ops_need_a_model() -> None:
    with pytest.raises(ValueError, match="model"):
        await generate(_cases(), ["paraphrase"], seed=0)

"""generate(): tier and cluster of derived cases, cache trust, concurrency, write_cases."""

from __future__ import annotations

import asyncio
import gc
import json
import logging
from pathlib import Path
from typing import Any

import pytest

from kasauti.models import Case
from kasauti.perturb import model_ops
from kasauti.perturb.generate import generate, write_cases
from kasauti.perturb.variant_cache import VariantCacheMiss

TEXT = "Please extract the total of 1234.50 INR from this invoice for the shop"
RULE_OPS = ["typos", "casing", "whitespace", "field_order", "distractor"]


def _cases() -> list[Case]:
    return [
        Case(
            id="c1",
            input={"text": TEXT, "meta": {"lang": "en", "pages": 2}},
            tier="safety",
        ),
        Case(id="c2", input={"b": "short note for the team", "a": 1}, cluster="k"),
    ]


async def test_a_derived_case_is_always_quality_tier() -> None:
    derived = await generate(_cases(), RULE_OPS, seed=0)
    assert derived
    assert {c.tier for c in derived} == {"quality"}


async def test_derived_cluster_is_the_source_cluster_or_case_prefixed_id() -> None:
    derived = await generate(_cases(), ["typos"], seed=0)
    by_id = {c.id: c for c in derived}
    assert by_id["c1~typos"].cluster == "case:c1"
    assert by_id["c2~typos"].cluster == "k"


async def _live_cache(tmp_path: Path, client: Any) -> Path:
    cache = tmp_path / "variants.jsonl"
    await generate(_cases(), ["paraphrase"], seed=0, client=client, model="m1", cache_path=cache)
    return cache


def _reshape_rows(cache: Path) -> None:
    """Edit the cached c1 variant so its non-prose value no longer matches the source."""
    rows = [json.loads(line) for line in cache.read_text(encoding="utf-8").splitlines()]
    for row in rows:
        if "meta" in row["input"]:
            row["input"]["meta"]["pages"] = 3
    text = "".join(json.dumps(row) + "\n" for row in rows)
    cache.write_text(text, encoding="utf-8", newline="\n")


async def test_an_edited_cache_row_with_another_shape_is_a_miss(
    tmp_path: Path, fake_client: Any, caplog: pytest.LogCaptureFixture
) -> None:
    cache = await _live_cache(tmp_path, fake_client)
    _reshape_rows(cache)
    caplog.set_level(logging.WARNING, logger="kasauti.perturb")
    with pytest.raises(VariantCacheMiss, match="c1"):
        await generate(_cases(), ["paraphrase"], seed=0, model="m1", cache_path=cache)
    warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert any("c1" in w for w in warnings)
    assert not any(TEXT in w or "reworded" in w for w in warnings)


async def test_an_edited_cache_row_is_regenerated_when_a_client_is_given(
    tmp_path: Path, fake_client: Any
) -> None:
    cache = await _live_cache(tmp_path, fake_client)
    _reshape_rows(cache)
    calls_before = len(fake_client.calls)
    again = await generate(
        _cases(), ["paraphrase"], seed=0, client=fake_client, model="m1", cache_path=cache
    )
    assert len(fake_client.calls) == calls_before + 1
    assert next(c for c in again if c.id == "c1~paraphrase").input["meta"]["pages"] == 2
    replay = await generate(_cases(), ["paraphrase"], seed=0, model="m1", cache_path=cache)
    assert [c.model_dump() for c in replay] == [c.model_dump() for c in again]


@pytest.mark.parametrize(
    ("attribute", "value"),
    [
        ("PARAPHRASE_SYSTEM", "Reword it. Token {token}."),
        ("USER_TEMPLATE", "<<<INPUT {token}>>>\n{input}\n<<<END INPUT {token}>>>\n"),
        ("FORMAT_VERSION", 999),
    ],
)
async def test_editing_a_prompt_or_the_format_version_invalidates_cached_variants(
    tmp_path: Path,
    fake_client: Any,
    monkeypatch: pytest.MonkeyPatch,
    attribute: str,
    value: Any,
) -> None:
    cache = await _live_cache(tmp_path, fake_client)
    rows = [json.loads(line) for line in cache.read_text(encoding="utf-8").splitlines()]
    assert all("prompt" in row for row in rows)
    monkeypatch.setattr(model_ops, attribute, value)
    with pytest.raises(VariantCacheMiss):
        await generate(_cases(), ["paraphrase"], seed=0, model="m1", cache_path=cache)


def _many_cases(n: int) -> list[Case]:
    return [Case(id=f"c{i:02d}", input={"text": f"case number {i} here"}) for i in range(n)]


async def test_model_generation_is_bounded_and_keeps_case_order(make_slow_client: Any) -> None:
    cases = _many_cases(10)
    # Later cases finish first, so completion order is the reverse of case order.
    # Steps of 20 ms stay distinct even with Windows' coarse timer.
    delays = {c.input["text"]: 0.02 * (10 - i) for i, c in enumerate(cases)}
    client = make_slow_client(delays)
    derived = await generate(cases, ["paraphrase"], seed=0, client=client, model="m")
    assert [c.id for c in derived] == [f"{c.id}~paraphrase" for c in cases]
    assert 1 < client.max_in_flight <= 4

    serial = make_slow_client(delays)
    await generate(cases, ["paraphrase"], seed=0, client=serial, model="m", concurrency=1)
    assert serial.max_in_flight == 1


class _FailOn:
    """Raises for one case's text, after a short wait; answers the rest slowly."""

    def __init__(self, bad_text: str) -> None:
        self.bad_text = bad_text
        self.finished = 0

    async def complete(self, model: str, system: str, user: str, *, json_schema: Any = None) -> str:
        await asyncio.sleep(0.01)
        if self.bad_text in user:
            raise RuntimeError("model outage")
        await asyncio.sleep(0.2)
        self.finished += 1
        raise AssertionError("a cancelled job must not finish")


@pytest.mark.filterwarnings("error::RuntimeWarning")
@pytest.mark.filterwarnings("error::pytest.PytestUnraisableExceptionWarning")
async def test_a_failing_job_cancels_the_rest_without_leaking_coroutines() -> None:
    cases = _many_cases(10)
    client = _FailOn(cases[0].input["text"])
    with pytest.raises(RuntimeError, match="outage"):
        await generate(cases, ["paraphrase"], seed=0, client=client, model="m")
    await asyncio.sleep(0.25)
    gc.collect()
    assert client.finished == 0


async def test_concurrency_must_be_positive() -> None:
    with pytest.raises(ValueError, match="concurrency"):
        await generate(_cases(), ["typos"], seed=0, concurrency=0)


async def test_write_cases_writes_sorted_lf_jsonl_without_defaults(tmp_path: Path) -> None:
    derived = await generate(_cases(), ["typos"], seed=0)
    path = tmp_path / "out" / "cases.inv.jsonl"
    write_cases(derived, path)
    raw = path.read_bytes()
    assert b"\r\n" not in raw
    assert raw.endswith(b"\n")
    lines = raw.decode("utf-8").splitlines()
    rows = [json.loads(line) for line in lines]
    assert [Case.model_validate(r) for r in rows] == derived
    for line, row in zip(lines, rows, strict=True):
        assert list(row) == sorted(row)
        assert line == json.dumps(row, sort_keys=True, ensure_ascii=False)
        assert "expected" not in row
        assert "tier" not in row
    write_cases(derived, path)
    assert path.read_bytes() == raw


def test_write_cases_with_no_cases_writes_an_empty_file(tmp_path: Path) -> None:
    path = tmp_path / "empty.jsonl"
    write_cases([], path)
    assert path.read_bytes() == b""

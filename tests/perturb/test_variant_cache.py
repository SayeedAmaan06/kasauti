"""The JSONL cache of model-backed variants."""

from __future__ import annotations

from pathlib import Path

import pytest

from kasauti.models import Case
from kasauti.perturb.variant_cache import VariantCache, source_hash


def test_put_then_get_survives_a_reload(tmp_path: Path) -> None:
    path = tmp_path / "sub" / "v.jsonl"
    case = Case(id="c", input={"text": "हिंदी text"})
    cache = VariantCache(path)
    assert cache.get(case, "paraphrase", "m") is None
    cache.put(case, "paraphrase", "m", {"text": "बदला"})
    reloaded = VariantCache(path)
    assert reloaded.get(case, "paraphrase", "m") == {"text": "बदला"}
    assert reloaded.get(case, "paraphrase", "other") is None
    assert reloaded.get(case, "language_switch:hi", "m") is None
    raw = path.read_bytes()
    assert b"\r\n" not in raw
    assert "बदला".encode() in raw


def test_key_is_the_source_input_not_the_id() -> None:
    a = Case(id="a", input={"x": "1", "y": "2"})
    b = Case(id="b", input={"y": "2", "x": "1"})
    assert source_hash(a) == source_hash(b)
    assert source_hash(a) != source_hash(Case(id="a", input={"x": "2"}))


def test_a_corrupt_line_is_an_error_naming_the_line(tmp_path: Path) -> None:
    path = tmp_path / "v.jsonl"
    path.write_text('{"source": "x"}\n\n', encoding="utf-8")
    with pytest.raises(ValueError, match="line 1"):
        VariantCache(path)
    path.write_text("not json\n", encoding="utf-8")
    with pytest.raises(ValueError, match="line 1"):
        VariantCache(path)


def test_cache_without_a_path_keeps_variants_in_memory() -> None:
    cache = VariantCache(None)
    case = Case(id="c", input={"t": "x y"})
    cache.put(case, "paraphrase", "m", {"t": "z"})
    assert cache.get(case, "paraphrase", "m") == {"t": "z"}


def test_callers_cannot_change_a_cached_variant() -> None:
    cache = VariantCache(None)
    case = Case(id="c", input={"t": "x y"})
    variant = {"t": ["z"]}
    cache.put(case, "paraphrase", "m", variant)
    variant["t"].append("put-side")
    got = cache.get(case, "paraphrase", "m")
    assert got is not None
    got["t"].append("get-side")
    assert cache.get(case, "paraphrase", "m") == {"t": ["z"]}

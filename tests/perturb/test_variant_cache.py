"""The JSONL cache of model-backed variants."""

from __future__ import annotations

import logging
from pathlib import Path

import pytest

from kasauti.models import Case
from kasauti.perturb.variant_cache import VariantCache, source_hash

P = "prompt-hash"


def test_put_then_get_survives_a_reload(tmp_path: Path) -> None:
    path = tmp_path / "sub" / "v.jsonl"
    case = Case(id="c", input={"text": "हिंदी text"})
    cache = VariantCache(path)
    assert cache.get(case, "paraphrase", "m", P) is None
    cache.put(case, "paraphrase", "m", P, {"text": "बदला"})
    reloaded = VariantCache(path)
    assert reloaded.get(case, "paraphrase", "m", P) == {"text": "बदला"}
    assert reloaded.get(case, "paraphrase", "other", P) is None
    assert reloaded.get(case, "language_switch:hi", "m", P) is None
    assert reloaded.get(case, "paraphrase", "m", "another-prompt") is None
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


def _filled(path: Path) -> tuple[Case, Case]:
    first, second = Case(id="a", input={"t": "one two"}), Case(id="b", input={"t": "three four"})
    cache = VariantCache(path)
    cache.put(first, "paraphrase", "m", P, {"t": "uno dos"})
    cache.put(second, "paraphrase", "m", P, {"t": "tres cuatro"})
    return first, second


def test_a_torn_final_line_is_skipped_with_a_warning(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    path = tmp_path / "v.jsonl"
    first, second = _filled(path)
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write('{"source": "abc", "op": "paraphrase", "input": {"t": "secret ha')
    caplog.set_level(logging.WARNING, logger="kasauti.perturb")
    cache = VariantCache(path)
    assert cache.get(first, "paraphrase", "m", P) == {"t": "uno dos"}
    assert cache.get(second, "paraphrase", "m", P) == {"t": "tres cuatro"}
    messages = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert any("line 3" in m for m in messages)
    assert not any("secret" in m for m in messages)


def test_an_append_after_a_torn_line_leaves_a_readable_file(tmp_path: Path) -> None:
    path = tmp_path / "v.jsonl"
    first, _ = _filled(path)
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write('{"source": "ab')
    third = Case(id="c", input={"t": "five six"})
    VariantCache(path).put(third, "paraphrase", "m", P, {"t": "cinco seis"})
    reloaded = VariantCache(path)
    assert reloaded.get(first, "paraphrase", "m", P) == {"t": "uno dos"}
    assert reloaded.get(third, "paraphrase", "m", P) == {"t": "cinco seis"}
    assert path.read_text(encoding="utf-8").count("\n") == 3


def test_a_complete_final_line_without_a_newline_is_kept(tmp_path: Path) -> None:
    path = tmp_path / "v.jsonl"
    first, second = _filled(path)
    path.write_bytes(path.read_bytes().rstrip(b"\n"))
    assert VariantCache(path).get(second, "paraphrase", "m", P) == {"t": "tres cuatro"}
    third = Case(id="c", input={"t": "five six"})
    VariantCache(path).put(third, "paraphrase", "m", P, {"t": "cinco seis"})
    reloaded = VariantCache(path)
    for case in (first, second, third):
        assert reloaded.get(case, "paraphrase", "m", P) is not None


def test_a_corrupt_line_before_the_last_stays_an_error(tmp_path: Path) -> None:
    path = tmp_path / "v.jsonl"
    _filled(path)
    lines = path.read_text(encoding="utf-8").splitlines()
    path.write_text(f"{lines[0]}\n{{broken\n{lines[1]}", encoding="utf-8", newline="\n")
    with pytest.raises(ValueError, match="line 2"):
        VariantCache(path)


def test_a_variant_holding_a_line_separator_character_round_trips(tmp_path: Path) -> None:
    path = tmp_path / "v.jsonl"
    case = Case(id="c", input={"t": "one two"})
    separators = (chr(0x2028), chr(0x2029), chr(0x85))
    variant = {"t": "first" + "middle".join(separators) + "end"}
    VariantCache(path).put(case, "paraphrase", "m", P, variant)
    assert VariantCache(path).get(case, "paraphrase", "m", P) == variant


def test_invalid_utf8_is_an_error_naming_the_file(tmp_path: Path) -> None:
    path = tmp_path / "v.jsonl"
    path.write_bytes(b'{"source": "\xff"}\n')
    with pytest.raises(ValueError, match="UTF-8"):
        VariantCache(path)


def test_cache_without_a_path_keeps_variants_in_memory() -> None:
    cache = VariantCache(None)
    case = Case(id="c", input={"t": "x y"})
    cache.put(case, "paraphrase", "m", P, {"t": "z"})
    assert cache.get(case, "paraphrase", "m", P) == {"t": "z"}


def test_callers_cannot_change_a_cached_variant() -> None:
    cache = VariantCache(None)
    case = Case(id="c", input={"t": "x y"})
    variant = {"t": ["z"]}
    cache.put(case, "paraphrase", "m", P, variant)
    variant["t"].append("put-side")
    got = cache.get(case, "paraphrase", "m", P)
    assert got is not None
    got["t"].append("get-side")
    assert cache.get(case, "paraphrase", "m", P) == {"t": ["z"]}

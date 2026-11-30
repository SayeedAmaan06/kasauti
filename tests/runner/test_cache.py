"""Output cache: keys, atomic writes, no errored entries, cached flag."""

from __future__ import annotations

from pathlib import Path

import pytest

from kasauti.cache import CACHE_SUBDIR, Cache, cache_key
from kasauti.models import Case, CaseOutput

CASE = Case(id="c1", input={"a": 1})


def test_key_is_stable_and_sensitive() -> None:
    key = cache_key("fp", CASE, 0)
    assert key == cache_key("fp", CASE, 0)
    assert len(key) == 64
    assert key != cache_key("fp2", CASE, 0)
    assert key != cache_key("fp", CASE, 1)
    assert key != cache_key("fp", CASE.model_copy(update={"input": {"a": 2}}), 0)
    assert key != cache_key("fp", CASE.model_copy(update={"id": "c2"}), 0)
    # Expected values do not change what the target returns.
    assert key == cache_key("fp", CASE.model_copy(update={"expected": {"x": 1}}), 0)


def test_put_then_get_sets_cached(tmp_path: Path) -> None:
    cache = Cache(tmp_path)
    key = cache_key("fp", CASE, 0)
    assert cache.get(key) is None
    out = CaseOutput(case_id="c1", trial=0, output={"y": 1}, latency_ms=5)
    cache.put(key, out)
    got = cache.get(key)
    assert got is not None
    assert got.cached is True
    assert got.model_copy(update={"cached": False}) == out
    files = list((tmp_path / CACHE_SUBDIR).iterdir())
    assert [f.name for f in files] == [f"{key}.json"]


def test_errored_output_is_never_cached(tmp_path: Path) -> None:
    cache = Cache(tmp_path)
    key = cache_key("fp", CASE, 0)
    cache.put(key, CaseOutput(case_id="c1", trial=0, error="boom"))
    assert cache.get(key) is None
    assert not (tmp_path / CACHE_SUBDIR).exists() or not any((tmp_path / CACHE_SUBDIR).iterdir())


def test_overwrite_is_atomic_and_leaves_no_temp(tmp_path: Path) -> None:
    cache = Cache(tmp_path)
    key = cache_key("fp", CASE, 0)
    cache.put(key, CaseOutput(case_id="c1", trial=0, output=1))
    cache.put(key, CaseOutput(case_id="c1", trial=0, output=2))
    got = cache.get(key)
    assert got is not None
    assert got.output == 2
    assert len(list((tmp_path / CACHE_SUBDIR).iterdir())) == 1


@pytest.mark.parametrize("bad", ["../escape", "a/b", "", "Z" * 64])
def test_rejects_unsafe_keys(tmp_path: Path, bad: str) -> None:
    cache = Cache(tmp_path)
    with pytest.raises(ValueError, match="cache key"):
        cache.get(bad)


def test_corrupt_entry_reads_as_miss(tmp_path: Path) -> None:
    cache = Cache(tmp_path)
    key = cache_key("fp", CASE, 0)
    cache.dir.mkdir(parents=True)
    (cache.dir / f"{key}.json").write_text("{not json", encoding="utf-8")
    assert cache.get(key) is None

"""A cache hit reads about the file's own size, never the whole size cap."""

from __future__ import annotations

from pathlib import Path
from typing import IO, Any

import pytest

from kasauti import cache as cache_module
from kasauti.cache import Cache, cache_key
from kasauti.models import Case, CaseOutput

CASE = Case(id="c1", input={"q": 1})


class _RecordingHandle:
    """Wraps a binary file handle and records every size passed to ``read``."""

    def __init__(self, inner: IO[bytes], sizes: list[int]) -> None:
        self._inner = inner
        self._sizes = sizes

    def read(self, size: int = -1) -> bytes:
        self._sizes.append(size)
        return self._inner.read(size)

    def __enter__(self) -> _RecordingHandle:
        return self

    def __exit__(self, *exc: object) -> None:
        self._inner.close()


def _record_reads(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    sizes: list[int] = []
    real_open = Path.open

    def recording_open(self: Path, mode: str = "r", *args: Any, **kwargs: Any) -> Any:
        handle = real_open(self, mode, *args, **kwargs)
        return _RecordingHandle(handle, sizes) if "b" in mode else handle

    monkeypatch.setattr(Path, "open", recording_open)
    return sizes


def test_a_cache_hit_requests_at_most_the_file_size_plus_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache = Cache(tmp_path)
    key = cache_key("fp", CASE, 0)
    cache.put(key, CaseOutput(case_id="c1", trial=0, output="X" * 500))
    size = (cache.dir / f"{key}.json").stat().st_size
    sizes = _record_reads(monkeypatch)

    out = cache.get(key)

    assert out is not None
    assert out.output == "X" * 500
    assert sizes, "the cache must read through the opened handle"
    assert all(0 <= s <= size + 1 for s in sizes), (sizes, size)


def test_a_file_that_grows_after_the_stat_is_still_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    cache = Cache(tmp_path)
    key = cache_key("fp", CASE, 0)
    cache.put(key, CaseOutput(case_id="c1", trial=0, output="X" * 50))
    path = cache.dir / f"{key}.json"
    monkeypatch.setattr(cache_module, "MAX_CACHE_FILE_BYTES", path.stat().st_size)
    real_open = Path.open

    def grow_then_open(self: Path, mode: str = "r", *args: Any, **kwargs: Any) -> Any:
        if self == path and "b" in mode:
            with real_open(self, "ab") as handle:
                handle.write(b" " * 10)
        return real_open(self, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", grow_then_open)
    caplog.set_level("WARNING")
    assert cache.get(key) is None
    assert "MAX_CACHE_FILE_BYTES" in caplog.text


def test_a_file_that_grows_under_the_cap_is_read_whole(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache = Cache(tmp_path)
    key = cache_key("fp", CASE, 0)
    cache.put(key, CaseOutput(case_id="c1", trial=0, output="short"))
    path = cache.dir / f"{key}.json"
    grown = CaseOutput(case_id="c1", trial=0, output="a much longer output " * 20)
    real_open = Path.open

    def grow_then_open(self: Path, mode: str = "r", *args: Any, **kwargs: Any) -> Any:
        if self == path and "b" in mode:
            path.write_text(grown.model_dump_json(), encoding="utf-8", newline="\n")
        return real_open(self, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", grow_then_open)
    out = cache.get(key)
    assert out is not None
    assert out.output == grown.output

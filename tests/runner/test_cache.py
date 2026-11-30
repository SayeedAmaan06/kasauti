"""Output cache: keys, atomic writes, no errored entries, cached flag."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from kasauti import cache as cache_module
from kasauti.cache import CACHE_SUBDIR, Cache, CacheDirError, CacheTrackingError, cache_key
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


def _symlink_dir(link: Path, target: Path) -> None:
    link.parent.mkdir(parents=True, exist_ok=True)
    try:
        link.symlink_to(target, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("this machine cannot create directory symlinks")


def test_refuses_default_dir_that_symlinks_outside_root(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    _symlink_dir(root / CACHE_SUBDIR, outside)
    with pytest.raises(CacheDirError, match="outside"):
        Cache(root)


def test_refuses_explicit_dir_inside_root_that_escapes(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    _symlink_dir(root / "cachelink", outside)
    with pytest.raises(CacheDirError):
        Cache(root, directory=root / "cachelink")
    with pytest.raises(CacheDirError):
        Cache(root, directory=Path("cachelink"))


def test_explicit_directory_is_used(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    chosen = tmp_path / "ci-cache"
    cache = Cache(root, directory=chosen)
    assert cache.dir == chosen.resolve()
    key = cache_key("fp", CASE, 0)
    cache.put(key, CaseOutput(case_id="c1", trial=0, output=1))
    assert (chosen / f"{key}.json").is_file()
    relative = Cache(root, directory=Path("my-cache"))
    assert relative.dir == (root / "my-cache").resolve()


def test_tracked_files_outside_a_repository_is_empty(tmp_path: Path) -> None:
    cache = Cache(tmp_path)
    assert cache.tracked_files() == []
    cache.put(cache_key("fp", CASE, 0), CaseOutput(case_id="c1", trial=0, output=1))
    if shutil.which("git") is not None:
        ceiling = {"GIT_CEILING_DIRECTORIES": str(tmp_path.parent)}
        with pytest.MonkeyPatch.context() as mp:
            for k, v in ceiling.items():
                mp.setenv(k, v)
            assert cache.tracked_files() == []


def test_tracked_files_without_git_is_empty(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache = Cache(tmp_path)
    cache.put(cache_key("fp", CASE, 0), CaseOutput(case_id="c1", trial=0, output=1))
    monkeypatch.setattr(cache_module, "resolve_executable", lambda *a, **k: None)
    assert cache.tracked_files() == []


def test_tracked_files_fails_closed_when_git_breaks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache = Cache(tmp_path)
    cache.put(cache_key("fp", CASE, 0), CaseOutput(case_id="c1", trial=0, output=1))
    monkeypatch.setattr(cache_module, "resolve_executable", lambda *a, **k: "git")
    dubious = subprocess.CompletedProcess(["git"], 128, b"", b"fatal: detected dubious ownership")
    monkeypatch.setattr(cache_module, "_run_git", lambda git, directory: dubious)
    with pytest.raises(CacheTrackingError, match="128"):
        cache.tracked_files()
    not_repo = subprocess.CompletedProcess(["git"], 128, b"", b"fatal: not a git repository")
    monkeypatch.setattr(cache_module, "_run_git", lambda git, directory: not_repo)
    assert cache.tracked_files() == []


def test_special_file_entry_is_a_miss(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cache = Cache(tmp_path)
    key = cache_key("fp", CASE, 0)
    cache.put(key, CaseOutput(case_id="c1", trial=0, output=1))
    monkeypatch.setattr(cache_module.stat, "S_ISREG", lambda mode: False)
    assert cache.get(key) is None


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
def test_tracked_files_lists_committed_cache_entries(tmp_path: Path) -> None:
    git = shutil.which("git")
    assert git is not None
    subprocess.run([git, "init", "-q", str(tmp_path)], check=True)
    cache = Cache(tmp_path)
    key = cache_key("fp", CASE, 0)
    cache.put(key, CaseOutput(case_id="c1", trial=0, output=1))
    cache.put(cache_key("fp", CASE, 1), CaseOutput(case_id="c1", trial=1, output=1))
    subprocess.run([git, "-C", str(tmp_path), "add", str(cache.dir / f"{key}.json")], check=True)
    assert cache.tracked_files() == [f"{key}.json"]


def test_corrupt_entry_reads_as_miss(tmp_path: Path) -> None:
    cache = Cache(tmp_path)
    key = cache_key("fp", CASE, 0)
    cache.dir.mkdir(parents=True)
    (cache.dir / f"{key}.json").write_text("{not json", encoding="utf-8")
    assert cache.get(key) is None

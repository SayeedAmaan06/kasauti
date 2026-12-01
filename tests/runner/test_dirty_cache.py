"""A dirty tree with no fingerprint globs never replays a stale output from the cache."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from kasauti.cli import app
from kasauti.manifest import cache_fingerprint
from kasauti.models import SuiteConfig
from kasauti.worktree import MAX_STATE_BYTES, worktree_state

GIT = shutil.which("git")
pytestmark = pytest.mark.skipif(GIT is None, reason="git is not installed")

CONFIG = """\
schema_version: 1
suites:
  - name: s
    target: {type: command, run: "{python} target.py", timeout_s: 30}
    cases: cases.jsonl
    checks:
      - {check: equals, field: y, metric: y}
"""
TARGET = """\
import json, sys
x = json.loads(sys.stdin.read())["x"]
print(json.dumps({"y": x * FACTOR}))
"""


def _git(root: Path, *args: str) -> None:
    assert GIT is not None
    subprocess.run(
        [GIT, "-c", "user.email=t@example.com", "-c", "user.name=t", *args],
        cwd=root,
        check=True,
        capture_output=True,
    )


def _target(root: Path, factor: int, note: str = "") -> None:
    text = TARGET.replace("FACTOR", str(factor)) + note
    (root / "target.py").write_text(text, encoding="utf-8", newline="\n")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    (root / "kasauti.yaml").write_text(CONFIG, encoding="utf-8", newline="\n")
    rows = [{"id": f"c{i}", "input": {"x": i}, "expected": {"y": 2 * i}} for i in range(3)]
    text = "".join(json.dumps(r) + "\n" for r in rows)
    (root / "cases.jsonl").write_text(text, encoding="utf-8", newline="\n")
    _target(root, 2)
    _git(root, "init", "-q")
    _git(root, "add", ".")
    _git(root, "commit", "-q", "-m", "init")
    return root


def _run(root: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, object]:
    monkeypatch.chdir(root)
    # Under .kasauti: a run file elsewhere in the tree is itself an uncommitted change.
    out = root / ".kasauti" / "run.json"
    result = CliRunner().invoke(app, ["run", "--suite", "s", "--out", str(out)])
    assert result.exit_code == 0, result.stdout + result.stderr
    data: dict[str, object] = json.loads(out.read_text(encoding="utf-8"))
    return data


def _passed(run: dict[str, object]) -> list[bool]:
    scores = run["scores"]
    assert isinstance(scores, list)
    return [r["passed"] for s in scores for r in s["results"]]


def test_breaking_the_target_on_a_dirty_tree_is_not_hidden_by_the_cache(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _target(repo, 2, note="# a harmless edit makes the tree dirty\n")
    first = _run(repo, monkeypatch)
    assert all(_passed(first))

    _target(repo, 3, note="# a harmless edit makes the tree dirty\n")
    second = _run(repo, monkeypatch)

    outputs = second["outputs"]
    assert isinstance(outputs, list)
    assert not any(o["cached"] for o in outputs)
    assert not all(_passed(second))


def test_the_same_dirty_tree_still_hits_the_cache(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _target(repo, 2, note="# dirty\n")
    _run(repo, monkeypatch)
    again = _run(repo, monkeypatch)
    outputs = again["outputs"]
    assert isinstance(outputs, list)
    assert all(o["cached"] for o in outputs)


def test_an_untracked_file_changes_the_working_tree_state(repo: Path) -> None:
    (repo / "helper.py").write_text("A = 1\n", encoding="utf-8")
    first = worktree_state(repo)
    (repo / "helper.py").write_text("A = 2\n", encoding="utf-8")
    assert first is not None
    assert worktree_state(repo) != first


def test_kasauti_output_is_not_part_of_the_state(repo: Path) -> None:
    _target(repo, 2, note="# dirty\n")
    first = worktree_state(repo)
    (repo / ".kasauti").mkdir()
    (repo / ".kasauti" / "x.json").write_text("{}", encoding="utf-8")
    assert worktree_state(repo) == first


def test_an_oversized_tree_disables_the_cache_and_says_so(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("kasauti.worktree.MAX_STATE_BYTES", 10)
    _target(repo, 2, note="# dirty, and larger than the limit\n")
    suite = SuiteConfig.model_validate(
        {"name": "s", "target": {"type": "command", "run": "x"}, "cases": "c.jsonl"}
    )
    assert cache_fingerprint(suite, repo) is None

    monkeypatch.chdir(repo)
    for _ in range(2):
        out = str(repo / ".kasauti" / "run.json")
        result = CliRunner().invoke(app, ["run", "--suite", "s", "--out", out])
        assert result.exit_code == 0, result.stdout + result.stderr
        assert result.stderr.count("cache is not used") == 1
        assert "0 from cache" in result.stdout
    assert MAX_STATE_BYTES > 10

"""Helpers for the Action tests: load the YAML files and run their bash steps locally."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
ACTION = ROOT / "action.yml"
WORKFLOWS = ROOT / ".github" / "workflows"
GATE = WORKFLOWS / "gate.yml"
RELEASE = WORKFLOWS / "release.yml"
SELFTEST = WORKFLOWS / "selftest.yml"
OWNED = (ACTION, GATE, RELEASE, SELFTEST)
EXPRESSION = re.compile(r"\$\{\{")


def load(path: Path) -> dict[Any, Any]:
    with path.open(encoding="utf-8") as fh:
        doc = yaml.safe_load(fh)
    assert isinstance(doc, dict), path
    return doc


def triggers(doc: Mapping[Any, Any]) -> Any:
    # PyYAML (YAML 1.1) reads a bare `on` key as the boolean True.
    return doc.get("on", doc.get(True))


def steps_of(doc: Mapping[Any, Any]) -> Iterator[tuple[str, dict[str, Any]]]:
    """Every step in an action (``runs.steps``) or a workflow (``jobs.*.steps``)."""
    if "runs" in doc:
        for step in doc["runs"].get("steps", []):
            yield "action", step
        return
    for name, job in doc.get("jobs", {}).items():
        for step in job.get("steps", []):
            yield name, step


def step_by_id(doc: Mapping[Any, Any], step_id: str) -> dict[str, Any]:
    for _, step in steps_of(doc):
        if step.get("id") == step_id:
            return step
    raise AssertionError(f"no step with id {step_id}")


def find_bash() -> str | None:
    """Git's bash on Windows (``bash.exe`` in System32 is WSL), the PATH bash elsewhere."""
    if sys.platform == "win32":
        git = shutil.which("git")
        if git is None:
            return None
        # git.exe sits in Git/cmd or Git/mingw64/bin depending on how the shell was started.
        here = Path(git).resolve()
        roots = [here.parent, *here.parents[1:3]]
        for root in roots:
            for candidate in (
                root / "bash.exe",
                root / "bin" / "bash.exe",
                root / "usr" / "bin" / "bash.exe",
            ):
                if candidate.is_file():
                    return str(candidate)
        return None
    return shutil.which("bash")


BASH = find_bash()
needs_bash = pytest.mark.skipif(BASH is None, reason="no POSIX bash on this machine")


def run_script(
    script: str,
    *,
    cwd: Path,
    env: Mapping[str, str],
    extra_path: Path | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run one ``run:`` block under bash with a clean, explicit environment."""
    assert BASH is not None
    with tempfile.TemporaryDirectory(prefix="kasauti-step-") as scratch:
        script_file = Path(scratch) / "step.sh"
        script_file.write_text(script, encoding="utf-8", newline="\n")
        return _bash(script_file, cwd=cwd, env=env, extra_path=extra_path)


def _bash(
    script_file: Path, *, cwd: Path, env: Mapping[str, str], extra_path: Path | None
) -> subprocess.CompletedProcess[str]:
    assert BASH is not None
    base_env = {k: v for k, v in os.environ.items() if not k.startswith(("KASAUTI_", "GITHUB_"))}
    full = {**base_env, **env}
    if extra_path is not None:
        full["PATH"] = str(extra_path) + os.pathsep + full.get("PATH", "")
    return subprocess.run(  # noqa: PLW1510 - callers check the return code
        [BASH, "--noprofile", "--norc", "-e", "-o", "pipefail", str(script_file)],
        cwd=cwd,
        env=full,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
    )


def read_outputs(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    lines = path.read_text(encoding="utf-8").splitlines()
    return dict(line.split("=", 1) for line in lines if "=" in line)


def git(cwd: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", *args], cwd=cwd, capture_output=True, text=True, check=True, encoding="utf-8"
    )
    return done.stdout.strip()


def make_two_commit_repo(tmp_path: Path) -> Path:
    """A git repo whose first commit says ``base`` and second says ``head``."""
    repo = tmp_path / "repo"
    (repo / "sub").mkdir(parents=True)
    git(repo, "init", "-q")
    git(repo, "config", "user.email", "selftest@example.invalid")
    git(repo, "config", "user.name", "selftest")
    git(repo, "config", "commit.gpgsign", "false")
    (repo / "sub" / "kasauti.yaml").write_text("side: base\n", encoding="utf-8", newline="\n")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "base")
    (repo / "sub" / "kasauti.yaml").write_text("side: head\n", encoding="utf-8", newline="\n")
    git(repo, "commit", "-q", "-am", "head")
    return repo

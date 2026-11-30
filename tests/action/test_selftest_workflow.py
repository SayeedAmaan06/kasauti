"""The self-test: the Action passes a clean toy run and blocks a regressed one."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import pytest
from action_helpers import ROOT, SELFTEST, git, load, needs_bash, run_script, step_by_id, triggers


@pytest.fixture(scope="module")
def selftest() -> dict[str, Any]:
    return load(SELFTEST)


def test_runs_on_pull_requests(selftest: dict[str, Any]) -> None:
    assert "pull_request" in triggers(selftest)


def test_permissions_read_only(selftest: dict[str, Any]) -> None:
    assert selftest["permissions"] == {"contents": "read"}
    for job in selftest["jobs"].values():
        assert job["permissions"] == {"contents": "read"}


def test_builds_both_toy_repos_from_fixtures(selftest: dict[str, Any]) -> None:
    script = step_by_id(selftest, "toy-repos")["run"]
    assert "fixtures/" in script
    assert 'run: "{python} toy_target.py --regress 0.2"' in script
    assert "grep -qF" in script, "a regress edit that does not apply must fail the step"
    assert "git worktree" not in script, "the Action makes the base worktree itself"


@needs_bash
def test_toy_repos_script_fails_loudly_when_the_regress_edit_misses(
    selftest: dict[str, Any], tmp_path: Path
) -> None:
    work = tmp_path / "ws"
    shutil.copytree(ROOT / "fixtures", work / "fixtures", ignore=shutil.ignore_patterns("runs"))
    cfg = work / "fixtures" / "kasauti.yaml"
    text = cfg.read_text(encoding="utf-8").replace('"{python} toy_target.py"', '"py toy.py"')
    cfg.write_text(text, encoding="utf-8", newline="\n")
    done = run_script(
        step_by_id(selftest, "toy-repos")["run"], cwd=work, env={"SELFTEST_SALT": "42-1"}
    )
    assert done.returncode != 0
    assert "regress edit did not apply" in done.stdout


def test_clean_run_must_pass(selftest: dict[str, Any]) -> None:
    clean = step_by_id(selftest, "clean")
    assert clean["uses"] == "./"
    assert "continue-on-error" not in clean
    assert clean["with"]["suite"] == "toy"
    assert str(clean["with"]["comment"]).lower() == "false"
    assert clean["with"]["base-ref"] == "HEAD~1"


def test_benign_and_regressed_runs_are_asserted(selftest: dict[str, Any]) -> None:
    for step_id in ("benign", "regressed"):
        step = step_by_id(selftest, step_id)
        assert step["uses"] == "./"
        assert step["continue-on-error"] is True
        assert str(step["with"]["comment"]).lower() == "false"
    check = step_by_id(selftest, "assert-blocked")
    assert check["env"]["GATE_OUTCOME"] == "${{ steps.regressed.outcome }}"
    assert check["env"]["GATE_EXIT"] == "${{ steps.regressed.outputs.exit-code }}"
    assert check["env"]["BENIGN_EXIT"] == "${{ steps.benign.outputs.exit-code }}"
    assert check["env"]["IS_FORK"] == "${{ steps.regressed.outputs.replay }}"
    assert "if" not in check, "the assertion must always run"


def test_every_run_salts_the_target_so_the_cache_is_cold(selftest: dict[str, Any]) -> None:
    step = step_by_id(selftest, "toy-repos")
    assert step["env"]["SELFTEST_SALT"] == "${{ github.run_id }}-${{ github.run_attempt }}"
    assert "${SELFTEST_SALT" in step["run"]


@needs_bash
@pytest.mark.parametrize(
    ("fork", "benign", "gate", "ok"),
    [
        ("false", ("success", "0"), ("failure", "1"), True),
        ("false", ("success", "0"), ("failure", "2"), False),  # an error is not a fail
        ("false", ("success", "0"), ("success", "0"), False),  # the gate stopped blocking
        ("false", ("failure", "1"), ("failure", "1"), False),  # a benign change was blocked
        ("false", ("success", "0"), ("skipped", ""), False),  # the gate never ran
        ("true", ("failure", "2"), ("failure", "2"), True),  # fork: cold cache, error
        ("true", ("success", "0"), ("failure", "2"), False),  # fork passed without secrets
        ("true", ("failure", "2"), ("failure", "1"), False),  # fork ran live somehow
    ],
)
def test_assertion_step_decides_correctly(
    selftest: dict[str, Any],
    tmp_path: Path,
    fork: str,
    benign: tuple[str, str],
    gate: tuple[str, str],
    ok: bool,
) -> None:
    env = {
        "IS_FORK": fork,
        "BENIGN_OUTCOME": benign[0],
        "BENIGN_EXIT": benign[1],
        "GATE_OUTCOME": gate[0],
        "GATE_EXIT": gate[1],
    }
    done = run_script(step_by_id(selftest, "assert-blocked")["run"], cwd=tmp_path, env=env)
    assert (done.returncode == 0) is ok, done.stdout


@needs_bash
def test_toy_repos_script_builds_the_three_repos(selftest: dict[str, Any], tmp_path: Path) -> None:
    work = tmp_path / "ws"
    shutil.copytree(ROOT / "fixtures", work / "fixtures", ignore=shutil.ignore_patterns("runs"))
    done = run_script(
        step_by_id(selftest, "toy-repos")["run"], cwd=work, env={"SELFTEST_SALT": "42-1"}
    )
    assert done.returncode == 0, done.stdout + done.stderr
    root = work / ".selftest"
    assert git(root / "clean", "diff", "--stat", "HEAD~1", "HEAD") == ""
    assert git(root / "benign", "diff", "--name-only", "HEAD~1", "HEAD") == "toy_target.py"
    target = (root / "benign" / "toy_target.py").read_text(encoding="utf-8")
    assert "# selftest run 42-1" in target
    cfg = (root / "regressed" / "kasauti.yaml").read_text(encoding="utf-8")
    assert 'run: "{python} toy_target.py --regress 0.2"' in cfg
    assert 'fingerprint: ["toy_target.py", "kasauti.yaml"]' in cfg
    assert git(root / "regressed", "diff", "--name-only", "HEAD~1", "HEAD") == "kasauti.yaml"

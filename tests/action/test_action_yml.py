"""The composite Action: inputs, install path, fork handling, cache and exit code."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from action_helpers import (
    ACTION,
    BASH,
    git,
    load,
    needs_bash,
    read_outputs,
    run_script,
    step_by_id,
    steps_of,
)

TRUSTED_PR = (
    "(github.event_name == 'pull_request' && "
    "github.event.pull_request.head.repo.full_name == github.repository)"
)


@pytest.fixture(scope="module")
def action() -> dict[str, Any]:
    return load(ACTION)


def _uses(action: dict[str, Any], prefix: str) -> list[dict[str, Any]]:
    return [s for _, s in steps_of(action) if str(s.get("uses", "")).startswith(prefix)]


def test_is_a_composite_action_without_docker_or_node(action: dict[str, Any]) -> None:
    assert action["runs"]["using"] == "composite"
    assert "image" not in action["runs"]
    assert "main" not in action["runs"]


def test_inputs_and_defaults(action: dict[str, Any]) -> None:
    inputs = action["inputs"]
    assert inputs["suite"]["required"] is True
    assert inputs["config"]["default"] == "kasauti.yaml"
    assert str(inputs["comment"]["default"]) == "true"
    assert str(inputs["show-inputs"]["default"]) == "false"
    for name in ("trials", "python-version", "working-directory"):
        assert name in inputs
        assert inputs[name].get("required", False) is False


def test_every_composite_step_names_its_shell(action: dict[str, Any]) -> None:
    for _, step in steps_of(action):
        if "run" in step:
            assert step.get("shell") == "bash", step.get("name")


def test_installs_kasauti_from_the_action_path(action: dict[str, Any]) -> None:
    install = step_by_id(action, "install")
    assert install["env"]["KASAUTI_ACTION_PATH"] == "${{ github.action_path }}"
    assert 'uv tool install --force --reinstall "$KASAUTI_ACTION_PATH"' in install["run"]
    assert _uses(action, "astral-sh/setup-uv@")


def test_base_commit_goes_into_a_second_worktree(action: dict[str, Any]) -> None:
    assert "git fetch --no-tags" in step_by_id(action, "prep")["run"]
    base = step_by_id(action, "base")
    assert "git worktree add --detach" in base["run"]
    names = [s.get("id") or s.get("uses", "") for _, s in steps_of(action)]
    restore = next(i for i, n in enumerate(names) if n.startswith("actions/cache/restore@"))
    # The cache is in place before the base side links to it.
    assert names.index("prep") < restore < names.index("base") < names.index("ci")


def test_fork_detection_trusts_only_named_events(action: dict[str, Any]) -> None:
    expr = step_by_id(action, "prep")["env"]["KASAUTI_IS_FORK"]
    # Fail closed: the expression lists what is trusted and negates it.
    assert expr.startswith("${{ !(")
    assert TRUSTED_PR in expr
    assert "github.actor != 'dependabot[bot]'" in expr
    for event in ("push", "workflow_dispatch", "schedule"):
        assert f"github.event_name == '{event}'" in expr
    assert "pull_request_target" not in expr
    assert action["outputs"]["replay"]["value"] == "${{ steps.prep.outputs.fork }}"


def test_token_is_given_only_when_commenting(action: dict[str, Any]) -> None:
    ci = step_by_id(action, "ci")
    token = ci["env"]["GITHUB_TOKEN"]
    assert "inputs.comment == 'true'" in token
    assert "steps.prep.outputs.fork == 'false'" in token
    assert token.endswith("&& github.token || '' }}")


def test_cli_output_cannot_issue_workflow_commands(action: dict[str, Any]) -> None:
    script = step_by_id(action, "ci")["run"]
    stop, run, resume = (
        script.index("::stop-commands::"),
        script.index('kasauti "${args[@]}"'),
        script.index('echo "::$stop::"'),
    )
    assert stop < run < resume


def test_restore_and_save_keys_agree(action: dict[str, Any]) -> None:
    (restore,) = _uses(action, "actions/cache/restore@")
    (save,) = _uses(action, "actions/cache/save@")
    assert restore["with"]["key"] == save["with"]["key"]
    assert restore["with"]["restore-keys"].strip() + "${{ github.run_id }}-" in save["with"]["key"]


def test_ci_step_runs_the_frozen_command(action: dict[str, Any]) -> None:
    ci = step_by_id(action, "ci")
    script = ci["run"]
    assert "args=(ci " in script
    for flag in ("--suite", "--base-dir", "--config", "--out-dir", "--replay", "--no-comment"):
        assert flag in script
    assert "--split" not in script
    assert ci["env"]["KASAUTI_IS_FORK"] == "${{ steps.prep.outputs.fork }}"


def test_cache_is_restored_with_restore_only_action(action: dict[str, Any]) -> None:
    assert not _uses(action, "actions/cache@"), "plain actions/cache saves from forks too"
    restore = _uses(action, "actions/cache/restore@")
    assert len(restore) == 1
    assert "kasauti-${{ runner.os }}-" in restore[0]["with"]["restore-keys"]


def test_forks_never_save_the_cache(action: dict[str, Any]) -> None:
    (save,) = _uses(action, "actions/cache/save@")
    assert "steps.prep.outputs.fork == 'false'" in save["if"]
    restore = _uses(action, "actions/cache/restore@")[0]
    assert save["with"]["path"] == restore["with"]["path"]


def test_out_dir_is_uploaded_as_an_artifact(action: dict[str, Any]) -> None:
    (upload,) = _uses(action, "actions/upload-artifact@")
    assert upload["with"]["path"] == "${{ steps.prep.outputs.out-dir }}"
    assert upload["if"].startswith("always()")
    # .kasauti/out is a dot directory: without this the artifact would be empty.
    assert upload["with"]["include-hidden-files"] is True
    # Distinct per suite, OS, directory and attempt, so matrix jobs and re-runs never collide.
    name = upload["with"]["name"]
    for part in ("steps.prep.outputs.scope", "github.run_attempt", "runner.os", "inputs.suite"):
        assert part in name


def test_fork_cache_miss_leaves_a_rerun_note(action: dict[str, Any]) -> None:
    note = step_by_id(action, "fork-note")
    assert "steps.prep.outputs.fork == 'true'" in note["if"]
    assert "steps.ci.outputs.exit-code == '2'" in note["if"]
    assert "maintainer" in note["run"]
    assert "GITHUB_STEP_SUMMARY" in note["run"]


def test_last_step_propagates_the_exit_code(action: dict[str, Any]) -> None:
    *_, (_, last) = steps_of(action)
    assert last["if"] == "always()"
    assert last["env"]["KASAUTI_EXIT"] == "${{ steps.ci.outputs.exit-code }}"
    assert action["outputs"]["exit-code"]["value"] == "${{ steps.ci.outputs.exit-code }}"


# --- the shell scripts, run for real under bash -----------------------------------------


def _ci_env(tmp_path: Path, **overrides: str) -> dict[str, str]:
    env = {
        "KASAUTI_SUITE": "toy",
        "KASAUTI_CONFIG": "kasauti.yaml",
        "KASAUTI_TRIALS": "",
        "KASAUTI_COMMENT": "true",
        "KASAUTI_SHOW_INPUTS": "false",
        "KASAUTI_IS_FORK": "false",
        "KASAUTI_BASE_DIR": "/tmp/base",
        "KASAUTI_OUT_DIR": ".kasauti/out",
        "KASAUTI_PR_NUMBER": "7",
        "GITHUB_OUTPUT": str(tmp_path / "out.txt"),
    }
    return {**env, **overrides}


def _fake_kasauti(tmp_path: Path, exit_code: int) -> tuple[Path, Path]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "argv.txt"
    fake = bin_dir / "kasauti"
    fake.write_text(
        f'#!/usr/bin/env bash\nprintf "%s\\n" "$@" > "{log.as_posix()}"\nexit {exit_code}\n',
        encoding="utf-8",
        newline="\n",
    )
    fake.chmod(0o755)
    return bin_dir, log


def _run_ci(action: dict[str, Any], tmp_path: Path, code: int = 0, **env: str) -> list[str]:
    work = tmp_path / "work"
    work.mkdir()
    bin_dir, log = _fake_kasauti(tmp_path, code)
    done = run_script(
        step_by_id(action, "ci")["run"],
        cwd=work,
        env=_ci_env(tmp_path, **env),
        extra_path=bin_dir,
    )
    assert done.returncode == 0, done.stderr
    assert read_outputs(tmp_path / "out.txt")["exit-code"] == str(code)
    return log.read_text(encoding="utf-8").splitlines()


@needs_bash
def test_same_repo_pull_request_comments(action: dict[str, Any], tmp_path: Path) -> None:
    argv = _run_ci(action, tmp_path, KASAUTI_TRIALS="3")
    assert argv[:7] == [
        "ci",
        "--config",
        "kasauti.yaml",
        "--suite",
        "toy",
        "--base-dir",
        "/tmp/base",
    ]
    assert "--replay" not in argv
    assert argv[argv.index("--trials") + 1] == "3"
    assert argv[argv.index("--pr") + 1] == "7"
    assert "--comment" in argv


@needs_bash
def test_fork_pull_request_replays_without_comment(action: dict[str, Any], tmp_path: Path) -> None:
    argv = _run_ci(action, tmp_path, KASAUTI_IS_FORK="true", KASAUTI_SHOW_INPUTS="true")
    assert "--replay" in argv
    assert "--no-comment" in argv
    assert "--comment" not in argv
    assert "--pr" not in argv
    assert "--show-inputs" in argv


@needs_bash
def test_comment_off_or_no_pr_means_no_comment(action: dict[str, Any], tmp_path: Path) -> None:
    argv = _run_ci(action, tmp_path, KASAUTI_PR_NUMBER="")
    assert "--no-comment" in argv
    assert "--comment" not in argv


@needs_bash
def test_ci_step_records_a_failing_exit_code(action: dict[str, Any], tmp_path: Path) -> None:
    _run_ci(action, tmp_path, code=1)


def _prep_env(tmp_path: Path, repo: Path, **overrides: str) -> dict[str, str]:
    env = {
        "KASAUTI_WORKDIR": "sub",
        "KASAUTI_CONFIG": "kasauti.yaml",
        "KASAUTI_SUITE": "toy",
        "KASAUTI_TRIALS": "",
        "KASAUTI_COMMENT": "true",
        "KASAUTI_SHOW_INPUTS": "false",
        "KASAUTI_IS_FORK": "false",
        "KASAUTI_BASE_REF": "",
        "KASAUTI_PR_BASE_SHA": overrides.get("KASAUTI_PR_BASE_SHA")
        or git(repo, "rev-parse", "HEAD~1"),
        "KASAUTI_PUSH_BEFORE": "",
        "KASAUTI_FETCH_TOKEN": "",
        "RUNNER_TEMP": str(tmp_path / "runner-temp"),
        "GITHUB_OUTPUT": str(tmp_path / "prep.txt"),
        "GITHUB_SERVER_URL": "https://github.com",
    }
    (tmp_path / "runner-temp").mkdir(exist_ok=True)
    return {**env, **overrides}


def _prep_and_base(
    action: dict[str, Any], tmp_path: Path, repo: Path, **overrides: str
) -> dict[str, str]:
    env = _prep_env(tmp_path, repo, **overrides)
    done = run_script(step_by_id(action, "prep")["run"], cwd=repo, env=env)
    assert done.returncode == 0, done.stdout + done.stderr
    out = read_outputs(tmp_path / "prep.txt")
    base_env = {
        "KASAUTI_BASE_SHA": out["base-sha"],
        "KASAUTI_BASE_ROOT": out["base-root"],
        "KASAUTI_BASE_DIR": out["base-dir"],
        "KASAUTI_CONFIG_DIR": out["config-dir"],
        "MSYS": "winsymlinks:nativestrict",
    }
    work = repo / env["KASAUTI_WORKDIR"]
    done = run_script(step_by_id(action, "base")["run"], cwd=work, env=base_env)
    assert done.returncode == 0, done.stdout + done.stderr
    return out


@needs_bash
def test_prep_and_base_check_out_the_base_commit(
    action: dict[str, Any], tmp_path: Path, two_commit_repo: Path
) -> None:
    out = _prep_and_base(action, tmp_path, two_commit_repo)
    assert out["fork"] == "false"
    base_yaml = Path(out["base-dir"]) / "kasauti.yaml"
    assert base_yaml.read_text(encoding="utf-8") == "side: base\n"
    assert out["cache-path"] == "sub/.kasauti/cache"
    assert out["out-dir"] == "sub/.kasauti/out"
    assert len(out["scope"]) == 16
    # The base side reads the cache the head side restored.
    (two_commit_repo / "sub" / ".kasauti" / "cache" / "probe").write_text("x", encoding="utf-8")
    shared = Path(out["base-dir"]) / ".kasauti" / "cache"
    assert shared.exists()
    if shared.is_symlink():
        assert (shared / "probe").read_text(encoding="utf-8") == "x"


@needs_bash
def test_prep_honours_an_explicit_base_ref(
    action: dict[str, Any], tmp_path: Path, two_commit_repo: Path
) -> None:
    out = _prep_and_base(
        action, tmp_path, two_commit_repo, KASAUTI_BASE_REF="HEAD", KASAUTI_IS_FORK="true"
    )
    assert out["fork"] == "true"
    assert (Path(out["base-dir"]) / "kasauti.yaml").read_text(encoding="utf-8") == "side: head\n"


@needs_bash
def test_base_step_can_run_twice(
    action: dict[str, Any], tmp_path: Path, two_commit_repo: Path
) -> None:
    _prep_and_base(action, tmp_path, two_commit_repo)
    (tmp_path / "prep.txt").unlink()
    out = _prep_and_base(action, tmp_path, two_commit_repo)
    assert (Path(out["base-dir"]) / "kasauti.yaml").is_file()


@needs_bash
@pytest.mark.parametrize(
    "bad",
    [
        {"KASAUTI_TRIALS": "0"},
        {"KASAUTI_TRIALS": "3; rm -rf /"},
        {"KASAUTI_COMMENT": "yes"},
        {"KASAUTI_SHOW_INPUTS": "1"},
        {"KASAUTI_PR_BASE_SHA": "", "KASAUTI_PUSH_BEFORE": "0" * 40},
        {"KASAUTI_BASE_REF": "no-such-ref"},
    ],
)
def test_prep_rejects_bad_inputs(
    action: dict[str, Any], tmp_path: Path, two_commit_repo: Path, bad: dict[str, str]
) -> None:
    env = _prep_env(tmp_path, two_commit_repo, **bad)
    done = run_script(step_by_id(action, "prep")["run"], cwd=two_commit_repo, env=env)
    assert done.returncode == 2
    assert "::error" in done.stdout


@needs_bash
@pytest.mark.parametrize(("code", "expected"), [("0", 0), ("1", 1), ("2", 2), ("", 2), ("9", 2)])
def test_exit_step_maps_codes(
    action: dict[str, Any], tmp_path: Path, code: str, expected: int
) -> None:
    *_, (_, last) = steps_of(action)
    done = run_script(last["run"], cwd=tmp_path, env={"KASAUTI_EXIT": code})
    assert done.returncode == expected


def test_bash_lookup_never_picks_wsl() -> None:
    assert BASH is None or "system32" not in BASH.lower()


@needs_bash
def test_prep_fetches_a_missing_base_commit_into_a_shallow_clone(
    action: dict[str, Any], tmp_path: Path, two_commit_repo: Path
) -> None:
    git(two_commit_repo, "config", "uploadpack.allowAnySHA1InWant", "true")
    base_sha = git(two_commit_repo, "rev-parse", "HEAD~1")
    clone = tmp_path / "clone"
    git(tmp_path, "clone", "-q", "--depth", "1", two_commit_repo.as_uri(), str(clone))
    assert git(clone, "rev-parse", "--is-shallow-repository") == "true"
    out = _prep_and_base(action, tmp_path, clone, KASAUTI_PR_BASE_SHA=base_sha)
    assert out["base-sha"] == base_sha
    assert (Path(out["base-dir"]) / "kasauti.yaml").read_text(encoding="utf-8") == "side: base\n"


@needs_bash
@pytest.mark.parametrize("bad", [{"KASAUTI_BASE_REF": "--output=x"}, {"KASAUTI_WORKDIR": "-x"}])
def test_prep_refuses_option_like_values(
    action: dict[str, Any], tmp_path: Path, two_commit_repo: Path, bad: dict[str, str]
) -> None:
    env = _prep_env(tmp_path, two_commit_repo, **bad)
    done = run_script(step_by_id(action, "prep")["run"], cwd=two_commit_repo, env=env)
    assert done.returncode == 2
    assert "must not start with '-'" in done.stdout


@needs_bash
def test_base_step_refuses_a_committed_cache_symlink(
    action: dict[str, Any], tmp_path: Path, two_commit_repo: Path
) -> None:
    env = _prep_env(tmp_path, two_commit_repo)
    done = run_script(step_by_id(action, "prep")["run"], cwd=two_commit_repo, env=env)
    assert done.returncode == 0, done.stdout + done.stderr
    out = read_outputs(tmp_path / "prep.txt")
    work = two_commit_repo / "sub"
    target = tmp_path / "elsewhere"
    target.mkdir()
    fake_link = work / ".kasauti"
    fake_link.mkdir()
    base_env = {
        "KASAUTI_BASE_SHA": out["base-sha"],
        "KASAUTI_BASE_ROOT": out["base-root"],
        "KASAUTI_BASE_DIR": out["base-dir"],
        "KASAUTI_CONFIG_DIR": out["config-dir"],
        "MSYS": "winsymlinks:nativestrict",
    }
    # Make .kasauti/cache a symlink with bash itself, so the check sees what bash sees.
    made = run_script(f'ln -s "{target.as_posix()}" .kasauti/cache', cwd=work, env=base_env)
    if made.returncode != 0:
        pytest.skip("this machine cannot create symlinks")
    done = run_script(step_by_id(action, "base")["run"], cwd=work, env=base_env)
    assert done.returncode == 2
    assert "symlink is not allowed" in done.stdout


@needs_bash
def test_ci_step_wraps_the_cli_in_stop_commands(action: dict[str, Any], tmp_path: Path) -> None:
    work = tmp_path / "work"
    work.mkdir()
    bin_dir, _ = _fake_kasauti(tmp_path, 0)
    done = run_script(
        step_by_id(action, "ci")["run"], cwd=work, env=_ci_env(tmp_path), extra_path=bin_dir
    )
    lines = done.stdout.splitlines()
    token = lines[0].removeprefix("::stop-commands::")
    assert len(token) == 32
    assert lines[-1] == f"::{token}::"

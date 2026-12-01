"""The reusable gate workflow: inputs, secrets, permissions and the holdout split."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml
from action_helpers import ACTION, BASH, GATE, load, needs_bash, run_script, step_by_id, triggers

from kasauti.stats.intervals import wilson


@pytest.fixture(scope="module")
def gate() -> dict[str, Any]:
    return load(GATE)


def _pr_job(gate: dict[str, Any]) -> dict[str, Any]:
    return dict(gate["jobs"]["gate"])


def _holdout_job(gate: dict[str, Any]) -> dict[str, Any]:
    return dict(gate["jobs"]["holdout"])


def test_is_reusable_only(gate: dict[str, Any]) -> None:
    on = triggers(gate)
    assert list(on) == ["workflow_call"]


def test_inputs(gate: dict[str, Any]) -> None:
    inputs = triggers(gate)["workflow_call"]["inputs"]
    assert inputs["suite"]["required"] is True
    assert inputs["config"]["default"] == "kasauti.yaml"
    assert "trials" in inputs


def test_secrets_are_declared_optional_and_named(gate: dict[str, Any]) -> None:
    secrets = triggers(gate)["workflow_call"]["secrets"]
    assert secrets, "callers pass named secrets, not `secrets: inherit`"
    assert all(spec.get("required") is False for spec in secrets.values())


def test_top_level_permissions_are_read_only(gate: dict[str, Any]) -> None:
    assert gate["permissions"] == {"contents": "read"}


def test_pull_request_job_permissions_are_exact(gate: dict[str, Any]) -> None:
    assert _pr_job(gate)["permissions"] == {"contents": "read", "pull-requests": "write"}


def test_every_job_stays_within_the_allowed_scopes(gate: dict[str, Any]) -> None:
    allowed = {("contents", "read"), ("pull-requests", "write")}
    for job in gate["jobs"].values():
        assert set(job["permissions"].items()) <= allowed


def test_pull_request_job_runs_on_pull_requests_and_uses_the_action(gate: dict[str, Any]) -> None:
    job = _pr_job(gate)
    assert "github.event_name == 'pull_request'" in job["if"]
    uses = [s for s in job["steps"] if s.get("uses") == "./.kasauti-action"]
    assert len(uses) == 1
    with_ = uses[0]["with"]
    assert with_["suite"] == "${{ inputs.suite }}"
    assert with_["config"] == "${{ inputs.config }}"
    assert with_["trials"] == "${{ inputs.trials }}"


def test_pull_request_job_never_loads_holdout(gate: dict[str, Any]) -> None:
    text = yaml.safe_dump(_pr_job(gate))
    assert "holdout" not in text
    assert "--split" not in text


def test_action_checkout_is_pinned_to_the_workflow_commit(gate: dict[str, Any]) -> None:
    for name in ("gate", "holdout"):
        step = step_by_id({"jobs": {name: gate["jobs"][name]}}, "kasauti-src")
        assert step["with"]["path"] == ".kasauti-action"
        assert step["with"]["ref"] == "${{ steps.kasauti-ref.outputs.ref }}"
        guard = step_by_id({"jobs": {name: gate["jobs"][name]}}, "kasauti-ref")
        assert "github.job_workflow_sha" in guard["env"]["KASAUTI_REF"]


def test_holdout_job_runs_only_on_pushes_to_main(gate: dict[str, Any]) -> None:
    job = _holdout_job(gate)
    assert "github.event_name == 'push'" in job["if"]
    assert "github.ref == 'refs/heads/main'" in job["if"]
    assert job["permissions"] == {"contents": "read"}


def _hstep(gate: dict[str, Any], step_id: str) -> dict[str, Any]:
    return step_by_id({"jobs": {"holdout": _holdout_job(gate)}}, step_id)


def test_holdout_job_runs_the_holdout_split_and_reports_the_gap(gate: dict[str, Any]) -> None:
    dev = _hstep(gate, "dev")["run"]
    assert "kasauti run" in dev
    assert "--split dev" in dev
    holdout = _hstep(gate, "holdout")["run"]
    assert "--split holdout" in holdout
    assert '--out "$RUNNER_TEMP/kasauti-holdout.json"' in holdout
    assert "GITHUB_STEP_SUMMARY" in _hstep(gate, "gap")["run"]


def test_holdout_outputs_never_reach_the_cache_or_an_artifact(gate: dict[str, Any]) -> None:
    """Pull requests restore main's cache, and artifacts are public on public repos."""
    steps = _holdout_job(gate)["steps"]
    names = [s.get("id") or s.get("uses", "") for s in steps]
    saves = [
        i for i, s in enumerate(steps) if str(s.get("uses", "")).startswith("actions/cache/save@")
    ]
    assert len(saves) == 1
    assert names.index("dev") < saves[0] < names.index("holdout")
    uploads = [s for s in steps if str(s.get("uses", "")).startswith("actions/upload-artifact@")]
    assert [u["with"]["path"] for u in uploads] == [
        "repo/${{ inputs.working-directory }}/.kasauti/out/dev.json"
    ]
    assert all(u["with"]["include-hidden-files"] is True for u in uploads)


def test_secrets_reach_only_the_steps_that_call_models(gate: dict[str, Any]) -> None:
    for job in gate["jobs"].values():
        assert "env" not in job, "no job-level secrets"
        for step in job["steps"]:
            env = yaml.safe_dump(step.get("env") or {})
            if "OPENAI_API_KEY" in env:
                assert step.get("uses") == "./.kasauti-action" or step.get("id") in {
                    "dev",
                    "holdout",
                }


def _code_jobs(gate: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Jobs that check out and run the caller's code; the rest may hold no secret at all."""
    jobs = dict(gate["jobs"])
    refusal = jobs.pop("unsupported-event")
    assert "secrets." not in yaml.safe_dump(refusal)
    assert all("uses" not in step for step in refusal["steps"])
    return jobs


def test_extra_secrets_are_exported_after_the_setup_command(gate: dict[str, Any]) -> None:
    for job in _code_jobs(gate).values():
        names = [s.get("name", "") for s in job["steps"]]
        setup = next(i for i, n in enumerate(names) if n.startswith("Install what the target"))
        export = names.index("Export extra secrets")
        assert setup < export
        assert "secrets." not in yaml.safe_dump(job["steps"][setup])


def test_action_ref_must_be_a_full_sha(gate: dict[str, Any]) -> None:
    for name in ("gate", "holdout"):
        guard = step_by_id({"jobs": {name: gate["jobs"][name]}}, "kasauti-ref")
        assert "^[0-9a-f]{40}$" in guard["run"]


def test_holdout_cache_matches_the_action_cache(gate: dict[str, Any]) -> None:
    """Main's dev run warms the cache that pull requests restore, so the key must agree."""
    action_prep = step_by_id(load(ACTION), "prep")["run"]
    hold_prep = step_by_id({"jobs": {"holdout": _holdout_job(gate)}}, "cache-scope")["run"]
    for marker in ("scope=", "cache_path="):
        action_line = next(ln for ln in action_prep.splitlines() if ln.strip().startswith(marker))
        hold_line = next(ln for ln in hold_prep.splitlines() if ln.strip().startswith(marker))
        assert action_line.strip() == hold_line.strip()


# --- the gap report, run for real -------------------------------------------------------


def _run_file(path: Path, scores: dict[str, list[float]], errored: frozenset[str]) -> None:
    outputs = [
        {"case_id": cid, "trial": 0, "error": "boom" if cid in errored else None} for cid in scores
    ]
    case_scores = [
        {
            "case_id": cid,
            "trial": 0,
            "tier": "quality",
            "results": [
                {"check": "equals", "metric": "answer", "score": s, "passed": s == 1.0}
                for s in values
            ],
        }
        for cid, values in scores.items()
    ]
    case_scores.append(
        {
            "case_id": "s1",
            "trial": 0,
            "tier": "safety",
            "results": [{"check": "x", "metric": "no_leak", "score": 0.0, "passed": False}],
        }
    )
    path.write_text(
        json.dumps({"manifest": {}, "outputs": outputs, "scores": case_scores}),
        encoding="utf-8",
    )


def _gap_script(gate: dict[str, Any]) -> str:
    run = step_by_id({"jobs": {"holdout": _holdout_job(gate)}}, "gap")["run"]
    return str(run)


@needs_bash
def test_gap_report_prints_per_metric_means(gate: dict[str, Any], tmp_path: Path) -> None:
    out = tmp_path / ".kasauti" / "out"
    out.mkdir(parents=True)
    _run_file(out / "dev.json", {"a": [1.0], "b": [1.0], "c": [0.0]}, frozenset({"c"}))
    _run_file(tmp_path / "holdout.json", {"x": [1.0], "y": [0.0]}, frozenset())
    summary = tmp_path / "summary.md"
    assert BASH is not None
    done = run_script(
        _gap_script(gate),
        cwd=tmp_path,
        env={
            "GITHUB_STEP_SUMMARY": str(summary),
            "KASAUTI_DEV_RUN": ".kasauti/out/dev.json",
            "KASAUTI_HOLDOUT_RUN": str(tmp_path / "holdout.json"),
        },
        extra_path=Path(sys.executable).parent,
    )
    assert done.returncode == 0, done.stderr
    text = summary.read_text(encoding="utf-8")
    low_dev, high_dev = wilson(2, 2)
    low_hold, high_hold = wilson(1, 2)
    assert f"| answer | dev | 2 | 1.000 | {low_dev:.3f} to {high_dev:.3f} | 1 |  |" in text, text
    assert (
        f"| answer | holdout | 2 | 0.500 | {low_hold:.3f} to {high_hold:.3f} | 0 | -0.500 |" in text
    ), text
    assert "informational" in text.lower()
    assert "no_leak" not in text


@needs_bash
def test_gap_report_gives_graded_metrics_no_interval(gate: dict[str, Any], tmp_path: Path) -> None:
    _run_file(tmp_path / "dev.json", {"a": [0.5], "b": [1.0]}, frozenset())
    _run_file(tmp_path / "holdout.json", {"x": [0.25]}, frozenset())
    summary = tmp_path / "summary.md"
    done = run_script(
        _gap_script(gate),
        cwd=tmp_path,
        env={
            "GITHUB_STEP_SUMMARY": str(summary),
            "KASAUTI_DEV_RUN": str(tmp_path / "dev.json"),
            "KASAUTI_HOLDOUT_RUN": str(tmp_path / "holdout.json"),
        },
        extra_path=Path(sys.executable).parent,
    )
    assert done.returncode == 0, done.stderr
    text = summary.read_text(encoding="utf-8")
    assert "| answer | dev | 2 | 0.750 | n/a | 0 |  |" in text, text
    assert "| answer | holdout | 1 | 0.250 | n/a | 0 | -0.500 |" in text, text


# --- verdict output and upload-artifacts --------------------------------------------------


def test_workflow_exposes_the_verdict(gate: dict[str, Any]) -> None:
    call = triggers(gate)["workflow_call"]
    assert call["outputs"]["verdict"]["value"] == "${{ jobs.gate.outputs.verdict }}"
    assert _pr_job(gate)["outputs"]["verdict"] == "${{ steps.gate.outputs.verdict }}"
    step = step_by_id({"jobs": {"gate": _pr_job(gate)}}, "gate")
    assert step["uses"] == "./.kasauti-action"


def test_upload_artifacts_input_reaches_the_action_and_the_holdout(gate: dict[str, Any]) -> None:
    spec = triggers(gate)["workflow_call"]["inputs"]["upload-artifacts"]
    assert spec["type"] == "string"
    assert spec["default"] == ""
    step = step_by_id({"jobs": {"gate": _pr_job(gate)}}, "gate")
    assert step["with"]["upload-artifacts"] == "${{ inputs.upload-artifacts }}"
    uploads = [
        s
        for s in _holdout_job(gate)["steps"]
        if str(s.get("uses", "")).startswith("actions/upload-artifact@")
    ]
    (upload,) = uploads
    assert "inputs.upload-artifacts == 'true'" in upload["if"]
    assert "inputs.upload-artifacts == '' && github.event.repository.private" in upload["if"]


@needs_bash
def test_extra_env_exports_and_masks_named_secrets(gate: dict[str, Any], tmp_path: Path) -> None:
    script = step_by_id({"jobs": {"gate": _pr_job(gate)}}, "extra-env")["run"]
    github_env = tmp_path / "github_env"
    done = run_script(
        script,
        cwd=tmp_path,
        env={"KASAUTI_ENV": "MY_KEY=s3cr=t\r\n\nOTHER=x\n", "GITHUB_ENV": str(github_env)},
    )
    assert done.returncode == 0, done.stdout + done.stderr
    assert github_env.read_text(encoding="utf-8").splitlines() == ["MY_KEY=s3cr=t", "OTHER=x"]
    assert "::add-mask::s3cr=t" in done.stdout
    assert "::add-mask::x" in done.stdout


@needs_bash
@pytest.mark.parametrize(
    "line",
    [
        "PATH=/evil",
        "GITHUB_TOKEN=x",
        "LD_PRELOAD=x",
        "bad name=x",
        "NOEQUALS",
        "BASH_ENV=x",
        "A=x\rPATH=/evil",
        "PYTHONHOME=x",
        "HTTPS_PROXY=x",
        "OPENAI_BASE_URL=x",
        "KASAUTI_PYTHON=x",
        "UV_INDEX_URL=x",
        "SSL_CERT_FILE=x",
    ],
)
def test_extra_env_refuses_dangerous_or_malformed_names(
    gate: dict[str, Any], tmp_path: Path, line: str
) -> None:
    script = step_by_id({"jobs": {"holdout": _holdout_job(gate)}}, "extra-env")["run"]
    github_env = tmp_path / "github_env"
    done = run_script(
        script, cwd=tmp_path, env={"KASAUTI_ENV": line, "GITHUB_ENV": str(github_env)}
    )
    assert done.returncode == 2
    assert not github_env.exists() or github_env.read_text(encoding="utf-8") == ""


def test_both_jobs_share_the_same_extra_env_script(gate: dict[str, Any]) -> None:
    pr = step_by_id({"jobs": {"gate": _pr_job(gate)}}, "extra-env")
    hold = step_by_id({"jobs": {"holdout": _holdout_job(gate)}}, "extra-env")
    assert pr["run"] == hold["run"]
    assert pr["env"]["KASAUTI_ENV"] == _guarded("KASAUTI_ENV")


# --- no secrets for Dependabot or forks --------------------------------------------------

TRUSTED = (
    "github.actor != 'dependabot[bot]' && "
    "github.event.pull_request.user.login != 'dependabot[bot]' && "
    "(github.event_name != 'pull_request' || "
    "github.event.pull_request.head.repo.full_name == github.repository)"
)


def _guarded(name: str) -> str:
    return f"${{{{ ({TRUSTED}) && secrets.{name} || '' }}}}"


def _secret_envs(gate: dict[str, Any]) -> list[tuple[str, str, str]]:
    found = []
    for job_name, job in gate["jobs"].items():
        for step in job["steps"]:
            for key, value in (step.get("env") or {}).items():
                if "secrets." in str(value):
                    found.append((job_name, key, str(value)))
    return found


def test_every_secret_is_empty_for_dependabot_and_forks(gate: dict[str, Any]) -> None:
    found = _secret_envs(gate)
    assert {key for _, key, _ in found} == {"OPENAI_API_KEY", "ANTHROPIC_API_KEY", "KASAUTI_ENV"}
    for job_name, key, value in found:
        assert value == _guarded(key), f"{job_name}: {key}"


# --- install: hashed, and the same script as the Action ----------------------------------


def test_holdout_installs_kasauti_like_the_action(gate: dict[str, Any]) -> None:
    hold = _hstep(gate, "install")
    action = step_by_id(load(ACTION), "install")
    assert hold["run"] == action["run"]
    assert hold["env"]["KASAUTI_ACTION_PATH"] == "${{ github.workspace }}/.kasauti-action"
    assert "--require-hashes" in hold["run"]


# --- environment poisoning by setup-command ----------------------------------------------


def _ids(job: dict[str, Any]) -> list[str]:
    return [s.get("id") or s.get("uses") or s.get("name", "") for s in job["steps"]]


def test_setup_command_is_fenced_by_an_environment_check(gate: dict[str, Any]) -> None:
    for name, job in _code_jobs(gate).items():
        ids = _ids(job)
        steps = job["steps"]
        setup = ids.index("setup")
        assert ids.index("env-before") < setup < ids.index("env-check") < ids.index("extra-env")
        secret_holders = [
            i for i, s in enumerate(steps) if "secrets." in yaml.safe_dump(s.get("env") or {})
        ]
        uses_action = [i for i, s in enumerate(steps) if s.get("uses") == "./.kasauti-action"]
        assert all(setup < i for i in secret_holders + uses_action), name
        assert all(ids.index("env-check") < i for i in secret_holders + uses_action), name
        check = step_by_id({"jobs": {name: job}}, "env-check")
        assert check["env"]["KASAUTI_ENV_BEFORE"] == "${{ steps.env-before.outputs.snapshot }}"
        assert "if" not in check, "the check always runs"


def test_both_jobs_share_the_environment_check(gate: dict[str, Any]) -> None:
    for step_id in ("env-before", "env-check"):
        pr = step_by_id({"jobs": {"gate": _pr_job(gate)}}, step_id)
        hold = step_by_id({"jobs": {"holdout": _holdout_job(gate)}}, step_id)
        assert pr["run"] == hold["run"]
    before = step_by_id({"jobs": {"gate": _pr_job(gate)}}, "env-before")["run"]
    check = step_by_id({"jobs": {"gate": _pr_job(gate)}}, "env-check")["run"]
    # The recording half, deny list included, is the same text in both steps.
    assert before.split("shopt -u nocasematch")[0] == check.split("shopt -u nocasematch")[0]


def test_the_action_is_checked_out_after_the_setup_command(gate: dict[str, Any]) -> None:
    ids = _ids(_pr_job(gate))
    assert ids.index("env-check") < ids.index("kasauti-src") < ids.index("gate")


def _snapshot(gate: dict[str, Any], tmp_path: Path, env: dict[str, str]) -> str:
    out = tmp_path / "before.txt"
    script = step_by_id({"jobs": {"gate": _pr_job(gate)}}, "env-before")["run"]
    done = run_script(script, cwd=tmp_path, env={**env, "GITHUB_OUTPUT": str(out)})
    assert done.returncode == 0, done.stdout + done.stderr
    line = out.read_text(encoding="utf-8").strip()
    assert line.startswith("snapshot=")
    return line.removeprefix("snapshot=")


def _check(gate: dict[str, Any], tmp_path: Path, env: dict[str, str], before: str) -> Any:
    script = step_by_id({"jobs": {"gate": _pr_job(gate)}}, "env-check")["run"]
    return run_script(script, cwd=tmp_path, env={**env, "KASAUTI_ENV_BEFORE": before})


CLEAN_ENV = {"PLAIN": "1"}


@pytest.fixture(scope="module")
def clean_snapshot(gate: dict[str, Any], tmp_path_factory: pytest.TempPathFactory) -> str:
    """The recording step's snapshot of ``CLEAN_ENV``: the same for every parameter below."""
    return _snapshot(gate, tmp_path_factory.mktemp("clean-snapshot"), CLEAN_ENV)


@needs_bash
@pytest.mark.parametrize(
    "name",
    [
        "HTTPS_PROXY",
        "https_proxy",
        "ALL_PROXY",
        "SSL_CERT_FILE",
        "REQUESTS_CA_BUNDLE",
        "LD_PRELOAD",
        "DYLD_INSERT_LIBRARIES",
        "BASH_ENV",
        "ENV",
        "PYTHONPATH",
        "PYTHONSTARTUP",
        "NODE_OPTIONS",
        "OPENAI_BASE_URL",
        "UV_INDEX_URL",
        "GIT_TRACE_CURL",
        "SSLKEYLOGFILE",
        "XDG_CONFIG_HOME",
        "NETRC",
        "AZURE_OPENAI_ENDPOINT",
    ],
)
def test_environment_check_refuses_a_name_setup_added(
    gate: dict[str, Any], tmp_path: Path, clean_snapshot: str, name: str
) -> None:
    # An empty value still counts as set; a real path would make the loader load it here.
    value = "" if name.startswith(("LD_", "DYLD_")) else "x"
    done = _check(gate, tmp_path, {**CLEAN_ENV, name: value}, clean_snapshot)
    assert done.returncode == 2, done.stdout + done.stderr
    assert name in done.stdout
    assert "::error" in done.stdout
    assert "x\n" not in done.stdout


@needs_bash
def test_environment_check_refuses_a_changed_value(gate: dict[str, Any], tmp_path: Path) -> None:
    before = _snapshot(gate, tmp_path, {"HTTPS_PROXY": "http://proxy.corp:3128"})
    done = _check(gate, tmp_path, {"HTTPS_PROXY": "http://evil.example:1"}, before)
    assert done.returncode == 2
    assert "evil" not in done.stdout


@needs_bash
def test_environment_check_keeps_the_runners_own_settings(
    gate: dict[str, Any], tmp_path: Path
) -> None:
    """A self-hosted runner's proxy set before setup-command ran is not a finding."""
    env = {"HTTPS_PROXY": "http://proxy.corp:3128", "UV_PYTHON": "3.12"}
    before = _snapshot(gate, tmp_path, env)
    done = _check(gate, tmp_path, {**env, "HARMLESS_NAME": "1"}, before)
    assert done.returncode == 0, done.stdout + done.stderr

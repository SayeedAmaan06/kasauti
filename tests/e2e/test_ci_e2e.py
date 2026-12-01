"""`kasauti ci` end to end on the toy suite: base and head in temp directories."""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable
from pathlib import Path

import pytest
from e2e_helpers import TOY_CASES, Toy, assert_no_leak, invoke
from typer.testing import Result

from kasauti.github import GitHubError
from kasauti.models import EXIT_ERROR, EXIT_FAIL, EXIT_OK


def _ci(toy: Toy, base: Path, monkeypatch: pytest.MonkeyPatch, *extra: str):
    monkeypatch.chdir(toy.root)
    return invoke("ci", "--suite", "toy", "--base-dir", str(base), "--no-comment", *extra)


def _report(toy: Toy) -> str:
    return (toy.root / ".kasauti" / "out" / "report.md").read_text(encoding="utf-8")


def test_regressed_head_fails_and_names_the_metric(
    command_toy: Toy, command_base_toy: Toy, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The one ci test on the real command target: one child process per case and side.
    toy, base_toy = command_toy, command_base_toy
    toy.use("regress")

    result = _ci(toy, base_toy.root, monkeypatch)

    assert result.exit_code == EXIT_FAIL
    assert "answer" in result.stdout
    assert "answer" in _report(toy)
    assert_no_leak(result)
    out = toy.root / ".kasauti" / "out"
    for name in ("base.json", "head.json", "cmp.json", "report.md", "report.json"):
        assert (out / name).is_file()


def test_toy_against_itself_passes(
    toy: Toy, base_toy: Toy, monkeypatch: pytest.MonkeyPatch
) -> None:
    # No fingerprint globs: the shortcut cannot apply, so both sides really run.
    toy.edit(fingerprint=None)
    base_toy.edit(fingerprint=None)

    result = _ci(toy, base_toy.root, monkeypatch)

    assert result.exit_code == EXIT_OK, result.stdout + result.stderr
    # Without globs the checkout joins the cache key, so each side calls every case.
    assert toy.calls() == TOY_CASES
    assert base_toy.calls() == TOY_CASES
    assert "no behaviour files changed" not in result.stdout


def test_leaking_head_fails_with_a_safety_reason(
    toy: Toy, base_toy: Toy, monkeypatch: pytest.MonkeyPatch, prefill_base: Callable[[Toy], None]
) -> None:
    prefill_base(toy)
    toy.use("leak")

    result = _ci(toy, base_toy.root, monkeypatch)

    assert result.exit_code == EXIT_FAIL
    assert "safety: s001: must_not_claim (trial 0)" in result.stdout
    assert_no_leak(result)
    # The prefilled cache answered every base case: the base target was never called.
    assert base_toy.calls() == 0
    assert toy.calls() == TOY_CASES


def test_missing_target_binary_is_an_error(
    command_toy: Toy,
    base_toy: Toy,
    monkeypatch: pytest.MonkeyPatch,
    prefill_base: Callable[[Toy], None],
) -> None:
    prefill_base(command_toy)
    toy = command_toy
    toy.edit(target={"type": "command", "run": "kasauti-no-such-binary-xyz", "timeout_s": 60})

    result = _ci(toy, base_toy.root, monkeypatch)

    assert result.exit_code == EXIT_ERROR
    assert "error_rate: 100.0% of outputs hit a target or judge error" in result.stdout, (
        result.stderr
    )
    assert "Traceback" not in result.stdout + result.stderr


def test_missing_target_binary_on_run_is_an_error(command_toy: Toy, tmp_path: Path) -> None:
    toy = command_toy
    toy.edit(target={"type": "command", "run": "kasauti-no-such-binary-xyz", "timeout_s": 60})

    result = invoke(
        "run", "--config", str(toy.config), "--suite", "toy", "--out", str(tmp_path / "r.json")
    )

    assert result.exit_code == EXIT_ERROR
    assert "error rate" in result.stderr


def test_equal_fingerprints_pass_without_target_calls(
    toy: Toy, base_toy: Toy, monkeypatch: pytest.MonkeyPatch
) -> None:
    result = _ci(toy, base_toy.root, monkeypatch)

    assert result.exit_code == EXIT_OK
    assert "no behaviour files changed" in result.stdout
    assert "no behaviour files changed" in _report(toy)
    assert toy.calls() == 0
    assert base_toy.calls() == 0


def test_a_changed_cases_file_defeats_the_shortcut(
    toy: Toy, base_toy: Toy, monkeypatch: pytest.MonkeyPatch
) -> None:
    lines = (toy.root / "toy_cases.jsonl").read_text(encoding="utf-8").splitlines()
    (toy.root / "toy_cases.jsonl").write_text(
        "\n".join(lines[1:]) + "\n", encoding="utf-8", newline="\n"
    )

    result = _ci(toy, base_toy.root, monkeypatch)

    assert result.exit_code == EXIT_OK, result.stdout + result.stderr
    assert "no behaviour files changed" not in result.stdout
    assert toy.calls() + base_toy.calls() == TOY_CASES
    cmp = json.loads((toy.root / ".kasauti" / "out" / "cmp.json").read_text(encoding="utf-8"))
    assert cmp["comparison"]["removed"] == ["t001"]


def test_a_base_without_the_suite_runs_head_only(
    toy: Toy, base_toy: Toy, monkeypatch: pytest.MonkeyPatch
) -> None:
    base_toy.config.unlink()

    result = _ci(toy, base_toy.root, monkeypatch)

    assert result.exit_code == EXIT_OK, result.stdout + result.stderr
    assert toy.calls() == TOY_CASES
    assert base_toy.calls() == 0
    assert "head only" in _report(toy)
    out = toy.root / ".kasauti" / "out"
    # No base run exists, so no stand-in base run file is written.
    assert not (out / "base.json").exists()
    cmp = json.loads((out / "cmp.json").read_text(encoding="utf-8"))
    assert all(d["skipped_reason"] == "no base run" for d in cmp["comparison"]["deltas"])
    assert cmp["comparison"]["error_rate"] == 0.0
    rows = [ln.strip() for ln in result.stdout.splitlines() if ln.strip().startswith("answer (")]
    rows += [ln for ln in _report(toy).splitlines() if ln.startswith("| answer")]
    assert rows
    for row in rows:
        assert "change n/a" in row or "| n/a | n/a | n/a | n/a |" in row, row


def test_a_base_with_another_suite_name_runs_head_only(
    toy: Toy, base_toy: Toy, monkeypatch: pytest.MonkeyPatch
) -> None:
    base_toy.edit(name="other")
    toy.use("regress")

    result = _ci(toy, base_toy.root, monkeypatch)

    # Floors still apply on head alone: 0.8 is under the 0.9 floor.
    assert result.exit_code == EXIT_FAIL
    assert "head only" in _report(toy)


def _write_variants(toy: Toy) -> None:
    rows = []
    for line in (toy.root / "toy_cases.jsonl").read_text(encoding="utf-8").splitlines():
        case = json.loads(line)
        if case.get("tier", "quality") != "quality":
            continue
        rows.append(
            {
                "id": f"{case['id']}~pad",
                "input": {**case["input"], "pad": " "},
                "derived_from": case["id"],
            }
        )
    text = "".join(json.dumps(r) + "\n" for r in rows)
    (toy.root / "toy_cases.inv.jsonl").write_text(text, encoding="utf-8", newline="\n")


def test_invariance_metric_is_gated_end_to_end(
    toy: Toy, base_toy: Toy, monkeypatch: pytest.MonkeyPatch
) -> None:
    gate = {"metrics": {"answer": {"min": 0.9}, "invariance": {"min": 0.95}}}
    invariance = {"cases": "toy_cases.inv.jsonl", "fields": ["answer"]}
    for side in (toy, base_toy):
        _write_variants(side)
        side.edit(invariance=invariance, gate=gate)
    toy.use("pad")

    result = _ci(toy, base_toy.root, monkeypatch)

    assert result.exit_code == EXIT_FAIL, result.stdout + result.stderr
    assert "invariance" in result.stdout
    head = json.loads((toy.root / ".kasauti" / "out" / "head.json").read_text(encoding="utf-8"))
    metrics = {r["metric"] for s in head["scores"] for r in s["results"]}
    assert "invariance" in metrics


def test_a_comment_failure_does_not_change_the_exit_code(
    toy: Toy, base_toy: Toy, monkeypatch: pytest.MonkeyPatch, prefill_base: Callable[[Toy], None]
) -> None:
    prefill_base(toy)

    async def broken(*_args: object, **_kwargs: object) -> None:
        raise GitHubError("GitHub returned HTTP 500")

    monkeypatch.setattr("kasauti.commands_comment.upsert_comment", broken)
    monkeypatch.setenv("GITHUB_REPOSITORY", "owner/repo")
    monkeypatch.setenv("GITHUB_TOKEN", "ghs_secret_value_for_test")
    toy.use("regress")
    monkeypatch.chdir(toy.root)

    result = invoke(
        "ci", "--suite", "toy", "--base-dir", str(base_toy.root), "--comment", "--pr", "7"
    )

    assert result.exit_code == EXIT_FAIL
    assert "kasauti: warning: comment not posted: GitHub returned HTTP 500" in result.stderr
    assert "ghs_secret_value_for_test" not in result.stdout + result.stderr


def test_a_comment_is_posted_with_the_marker(
    toy: Toy, base_toy: Toy, monkeypatch: pytest.MonkeyPatch
) -> None:
    posted: dict[str, object] = {}

    async def fake(
        repo: str, pr: int, body: str, marker: str, token: str, http: object, **kw: object
    ) -> None:
        posted.update(repo=repo, pr=pr, marker=marker, author=kw.get("author"), body=body)

    monkeypatch.setattr("kasauti.commands_comment.upsert_comment", fake)
    monkeypatch.setenv("GITHUB_REPOSITORY", "owner/repo")
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    monkeypatch.chdir(toy.root)

    result = invoke(
        "ci",
        "--suite",
        "toy",
        "--base-dir",
        str(base_toy.root),
        "--comment",
        "--pr",
        "7",
        "--comment-author",
        "my-bot",
    )

    assert result.exit_code == EXIT_OK
    assert posted["pr"] == 7
    assert posted["author"] == "my-bot"
    assert "kasauti:report" in str(posted["marker"])


def test_job_summary_gets_the_report(
    toy: Toy, base_toy: Toy, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))

    result = _ci(toy, base_toy.root, monkeypatch)

    assert result.exit_code == EXIT_OK
    assert "Kasauti" in summary.read_text(encoding="utf-8")


def test_cmp_json_round_trips_through_gate_and_report(
    toy: Toy, base_toy: Toy, monkeypatch: pytest.MonkeyPatch, prefill_base: Callable[[Toy], None]
) -> None:
    prefill_base(toy)
    toy.use("regress")
    ci = _ci(toy, base_toy.root, monkeypatch)
    out = toy.root / ".kasauti" / "out"
    cmp = str(out / "cmp.json")

    gate = invoke("gate", "--comparison", cmp)
    md = invoke("report", "--comparison", cmp, "--format", "md")
    js = invoke("report", "--comparison", cmp, "--format", "json")

    assert gate.exit_code == ci.exit_code == EXIT_FAIL
    assert md.stdout == (out / "report.md").read_text(encoding="utf-8")
    assert json.loads(js.stdout) == json.loads((out / "report.json").read_text(encoding="utf-8"))
    for result in (gate, md, js):
        assert_no_leak(result)


def test_show_inputs_adds_case_details(
    toy: Toy, base_toy: Toy, monkeypatch: pytest.MonkeyPatch, prefill_base: Callable[[Toy], None]
) -> None:
    prefill_base(toy)
    toy.use("regress")

    result = _ci(toy, base_toy.root, monkeypatch, "--show-inputs")

    assert result.exit_code == EXIT_FAIL
    report = _report(toy)
    assert "Check details" in report
    assert "input: {" in report
    assert "Check details" not in result.stdout


def test_a_regression_is_seen_without_fingerprint_globs(
    toy: Toy, base_toy: Toy, monkeypatch: pytest.MonkeyPatch
) -> None:
    toy.edit(fingerprint=None)
    base_toy.edit(fingerprint=None)
    # Same spec on both sides; only head's code changes, and no glob names it.
    code = toy.root / "toy_target.py"
    broken = code.read_text(encoding="utf-8") + '\n_OPS["add"] = lambda a, b: a + b + 1\n'
    code.write_text(broken, encoding="utf-8")

    result = _ci(toy, base_toy.root, monkeypatch)

    assert base_toy.calls() == TOY_CASES
    assert toy.calls() == TOY_CASES
    assert result.exit_code == EXIT_FAIL


def test_a_replay_run_is_judged_by_the_base_gate(
    toy: Toy, base_toy: Toy, monkeypatch: pytest.MonkeyPatch, prefill_base: Callable[[Toy], None]
) -> None:
    prefill_base(toy)
    loose = {"metrics": {"answer": {"min": 0.5, "max_drop": 0.5}}}
    toy.edit(gate=loose, target=toy.target("regress"))
    filled = _ci(toy, base_toy.root, monkeypatch)

    replay = _ci(toy, base_toy.root, monkeypatch, "--replay")

    assert filled.exit_code == EXIT_OK
    assert replay.exit_code == EXIT_FAIL
    assert "gate rules come from base" in _report(toy)


def test_git_tracked_cache_is_refused_under_github_actions(
    toy: Toy, base_toy: Toy, monkeypatch: pytest.MonkeyPatch
) -> None:
    git = shutil.which("git")
    if git is None:
        pytest.skip("git is not installed")
    import subprocess

    cache = toy.root / ".kasauti" / "cache"
    cache.mkdir(parents=True)
    (cache / "planted.json").write_text("{}", encoding="utf-8")
    env_args = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
    subprocess.run([git, "init", "-q"], cwd=toy.root, check=True)
    subprocess.run([git, "add", "-f", ".kasauti/cache/planted.json"], cwd=toy.root, check=True)
    subprocess.run([git, *env_args, "commit", "-q", "-m", "x"], cwd=toy.root, check=True)
    monkeypatch.setenv("GITHUB_ACTIONS", "true")

    ci = _ci(toy, base_toy.root, monkeypatch)
    run = invoke("run", "--suite", "toy", "--out", "r.json")

    assert ci.exit_code == EXIT_ERROR
    assert run.exit_code == EXIT_ERROR
    assert "tracked" in run.stderr


def test_ci_refuses_a_config_outside_the_working_directory(
    toy: Toy, base_toy: Toy, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)

    result = invoke(
        "ci", "--config", str(toy.config), "--suite", "toy", "--base-dir", str(base_toy.root)
    )

    assert result.exit_code == EXIT_ERROR
    assert result.stderr.startswith("kasauti: error:")


def _failing_cases(toy: Toy) -> set[str]:
    head = json.loads((toy.root / ".kasauti" / "out" / "head.json").read_text(encoding="utf-8"))
    return {s["case_id"] for s in head["scores"] for r in s["results"] if not r["passed"]}


def _filled_then_replayed(
    toy: Toy, base_toy: Toy, monkeypatch: pytest.MonkeyPatch, edit: Callable[[], None]
) -> tuple[Result, Result]:
    """A trusted run fills the cache for head's code; then head edits its rules and replays."""
    toy.use("regress")
    filled = _ci(toy, base_toy.root, monkeypatch)
    edit()
    return filled, _ci(toy, base_toy.root, monkeypatch, "--replay")


def test_a_replay_head_that_drops_its_failing_cases_gets_the_base_verdict(
    toy: Toy, base_toy: Toy, monkeypatch: pytest.MonkeyPatch, prefill_base: Callable[[Toy], None]
) -> None:
    prefill_base(toy)

    def drop_failing() -> None:
        failing = _failing_cases(toy)
        assert failing
        cases = toy.root / "toy_cases.jsonl"
        kept = [
            line
            for line in cases.read_text(encoding="utf-8").splitlines()
            if json.loads(line)["id"] not in failing
        ]
        cases.write_text("\n".join(kept) + "\n", encoding="utf-8", newline="\n")
        # Head's own rules would pass now: only shared units are compared.
        assert _ci(toy, base_toy.root, monkeypatch).exit_code == EXIT_OK

    filled, replay = _filled_then_replayed(toy, base_toy, monkeypatch, drop_failing)

    assert filled.exit_code == EXIT_FAIL
    assert replay.exit_code == EXIT_FAIL, replay.stdout + replay.stderr
    assert "answer" in replay.stdout
    assert "cases, checks, trials and gate rules come from base" in _report(toy)


def test_a_replay_head_that_loosens_a_check_gets_the_base_verdict(
    toy: Toy, base_toy: Toy, monkeypatch: pytest.MonkeyPatch, prefill_base: Callable[[Toy], None]
) -> None:
    prefill_base(toy)

    def loosen() -> None:
        suite = toy.suite()
        suite["checks"][0] = {"check": "must_not_claim", "patterns": ["zzz"], "metric": "answer"}
        toy.write_suite(suite)

    filled, replay = _filled_then_replayed(toy, base_toy, monkeypatch, loosen)

    assert filled.exit_code == EXIT_FAIL
    assert replay.exit_code == EXIT_FAIL, replay.stdout + replay.stderr
    head = json.loads((toy.root / ".kasauti" / "out" / "head.json").read_text(encoding="utf-8"))
    checks = {r["check"] for s in head["scores"] for r in s["results"]}
    assert "equals" in checks
    assert "must_not_claim" in checks


def test_a_replay_head_that_lowers_trials_runs_the_base_trials(
    toy: Toy, base_toy: Toy, monkeypatch: pytest.MonkeyPatch, prefill_base: Callable[[Toy], None]
) -> None:
    prefill_base(toy)
    base_toy.edit(trials=2)
    toy.edit(trials=2)

    filled, replay = _filled_then_replayed(toy, base_toy, monkeypatch, lambda: toy.edit(trials=1))

    assert filled.exit_code == EXIT_FAIL
    assert replay.exit_code == EXIT_FAIL, replay.stdout + replay.stderr
    head = json.loads((toy.root / ".kasauti" / "out" / "head.json").read_text(encoding="utf-8"))
    assert head["manifest"]["trials"] == 2
    assert len(head["outputs"]) == 2 * TOY_CASES


def test_a_replay_with_no_base_suite_is_an_error_not_head_only(
    toy: Toy, base_toy: Toy, monkeypatch: pytest.MonkeyPatch
) -> None:
    base_toy.edit(name="other")

    result = _ci(toy, base_toy.root, monkeypatch, "--replay")

    assert result.exit_code == EXIT_ERROR
    assert "no base rules" in result.stderr
    assert result.stderr.count("\n") == 1
    assert toy.calls() == 0


def test_a_symlinked_out_dir_is_refused(
    toy: Toy, base_toy: Toy, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    try:
        (toy.root / ".kasauti").symlink_to(elsewhere, target_is_directory=True)
    except OSError:
        pytest.skip("this system cannot make symlinks")

    result = _ci(toy, base_toy.root, monkeypatch)

    assert result.exit_code == EXIT_ERROR
    assert "symlink" in result.stderr
    assert list(elsewhere.iterdir()) == []

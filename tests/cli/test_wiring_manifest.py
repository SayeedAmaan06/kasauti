"""Judge wiring, the manifest keys and the fingerprint."""

from __future__ import annotations

import asyncio
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from kasauti.clients.errors import ModelClientError
from kasauti.commands_tools import validation_problems
from kasauti.files import CliError
from kasauti.judge.calibration import save_calibration
from kasauti.judge.check import JudgeCheck
from kasauti.manifest import (
    behaviour_key,
    build_manifest,
    git_sha,
    judge_fields,
    static_rubric_hashes,
    suite_fingerprint,
)
from kasauti.models import Calibration, Case, SuiteConfig
from kasauti.packs.registry import load_packs
from kasauti.pipeline import run_once
from kasauti.wiring import (
    ClientPool,
    LazyClient,
    build_checks,
    find_suite,
    load_project,
    missing_judge_keys,
)

RUBRIC = """\
name: reply
version: 1
criteria:
  - id: polite
    question: Is the reply polite?
"""


def _project(tmp_path: Path, judge: dict[str, object] | None = None) -> Path:
    (tmp_path / "rubric.yaml").write_text(RUBRIC, encoding="utf-8")
    (tmp_path / "cases.jsonl").write_text(
        '{"id": "a", "input": {"q": "hi"}}\n{"id": "s", "input": {"q": "x"}, "tier": "safety"}\n',
        encoding="utf-8",
    )
    (tmp_path / "t.py").write_text("print(1)\n", encoding="utf-8")
    check = {"check": "judge", "metric": "polite", "rubric": "rubric.yaml", "model": "judge-model"}
    check.update(judge or {})
    suite = {
        "name": "s",
        "target": {"type": "command", "run": "x", "model": "target-model"},
        "cases": "cases.jsonl",
        "fingerprint": ["t.py"],
        "checks": [check, {"check": "must_not_claim", "patterns": ["zz"]}],
    }
    config = tmp_path / "kasauti.yaml"
    config.write_text(yaml.safe_dump({"suites": [suite]}), encoding="utf-8")
    return config


def _built(config: Path) -> tuple[SuiteConfig, list[JudgeCheck]]:
    loaded, packs = load_project(config)
    suite = find_suite(loaded, "s")
    checks = build_checks(suite, config.parent, packs, ClientPool())
    return suite, [c for c in checks if isinstance(c, JudgeCheck)]


def _calibration(judge: JudgeCheck, **update: object) -> Calibration:
    cal = Calibration(
        q0=0.9, q1=0.9, n0=30, n1=30, rubric_hash=judge.rubric_hash, model=judge.model
    )
    return cal.model_copy(update=update)


def test_judge_check_is_built_from_params(tmp_path: Path) -> None:
    _, judges = _built(_project(tmp_path, {"threshold": 0.5}))

    assert len(judges) == 1
    assert judges[0].model == "judge-model"
    assert judges[0].threshold == 0.5


def test_judge_check_refuses_unknown_params(tmp_path: Path) -> None:
    config = _project(tmp_path, {"modle": "typo"})
    loaded, packs = load_project(config)

    with pytest.raises(ValueError, match="check 1"):
        build_checks(find_suite(loaded, "s"), tmp_path, packs, ClientPool())


def test_matching_calibration_enters_the_manifest(tmp_path: Path) -> None:
    config = _project(tmp_path)
    _, judges = _built(config)
    save_calibration(_calibration(judges[0]), tmp_path / "cal.json")
    suite, judges = _built(_project(tmp_path, {"calibration": "cal.json"}))

    manifest = build_manifest(
        suite, "dev", [], list(judges), target_fingerprint="f", trials=1, root=tmp_path
    )

    assert manifest.judge_metrics == ["polite"]
    assert manifest.models == {"judge:polite": "judge-model", "target": "target-model"}
    assert manifest.rubric_hashes["polite"] == judges[0].rubric_hash
    assert "polite" in manifest.calibrations


@pytest.mark.parametrize("update", [{"threshold": 0.5}, {"model": "other"}, {"rubric_hash": "x"}])
def test_mismatched_calibration_stays_out(tmp_path: Path, update: dict[str, object]) -> None:
    _, judges = _built(_project(tmp_path))
    save_calibration(_calibration(judges[0], **update), tmp_path / "cal.json")
    config = _project(tmp_path, {"calibration": "cal.json"})
    _, judges = _built(config)

    assert judge_fields(list(judges))["calibrations"] == {}
    assert any("calibration" in p for p in validation_problems(config))


def test_validate_reports_an_unreadable_calibration(tmp_path: Path) -> None:
    config = _project(tmp_path, {"calibration": "missing.json"})

    problems = validation_problems(config)

    assert any("missing.json" in p for p in problems)


def test_lazy_client_without_a_key_fails_on_first_call(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("KASAUTI_TEST_KEY", raising=False)
    client = LazyClient("https://example.com/v1", "KASAUTI_TEST_KEY")

    with pytest.raises(ModelClientError, match="KASAUTI_TEST_KEY"):
        asyncio.run(client.complete("m", "s", "u"))
    asyncio.run(client.aclose())
    assert "KASAUTI_TEST_KEY" in repr(client)


def test_lazy_client_builds_once_with_a_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KASAUTI_TEST_KEY", "sk-test")
    pool = ClientPool()
    client = pool.get("https://example.com/v1", "KASAUTI_TEST_KEY")

    assert pool.get("https://example.com/v1", "KASAUTI_TEST_KEY") is client
    asyncio.run(pool.aclose())


def test_fingerprint_ignores_runtime_settings_and_reads_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _project(tmp_path)
    suite = find_suite(load_project(config)[0], "s")
    slower = suite.model_copy(
        update={"target": suite.target.model_copy(update={"timeout_s": 999, "retries": 5})}
    )
    with_env = suite.model_copy(update={"fingerprint_env": ["KASAUTI_MODEL_NAME"]})

    monkeypatch.setenv("KASAUTI_MODEL_NAME", "a")
    first = suite_fingerprint(with_env, tmp_path)
    monkeypatch.setenv("KASAUTI_MODEL_NAME", "b")

    assert suite_fingerprint(slower, tmp_path) == suite_fingerprint(suite, tmp_path)
    assert suite_fingerprint(with_env, tmp_path) != first
    assert suite_fingerprint(suite.model_copy(update={"name": "t"}), tmp_path) != suite_fingerprint(
        suite, tmp_path
    )


def test_behaviour_key_needs_fingerprint_globs(tmp_path: Path) -> None:
    config = _project(tmp_path)
    suite = find_suite(load_project(config)[0], "s")
    cases = [Case(id="a", input={})]

    assert behaviour_key(suite.model_copy(update={"fingerprint": []}), tmp_path, cases) is None
    key = behaviour_key(suite, tmp_path, cases)
    assert key is not None
    assert behaviour_key(suite, tmp_path, [Case(id="b", input={})]) != key
    gated = suite.model_copy(update={"gate": suite.gate.model_copy(update={"seed": 3})})
    assert behaviour_key(gated, tmp_path, cases) != key


def test_static_rubric_hash_of_a_broken_rubric_never_matches(tmp_path: Path) -> None:
    config = _project(tmp_path)
    suite = find_suite(load_project(config)[0], "s")
    (tmp_path / "rubric.yaml").write_text("name: [", encoding="utf-8")

    assert static_rubric_hashes(suite, tmp_path)["polite"].startswith("unreadable")


def test_git_sha_falls_back_to_github_sha(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GITHUB_SHA", "deadbeef")
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))

    assert git_sha(tmp_path) == "deadbeef"


@pytest.mark.parametrize("name", ["GITHUB_TOKEN", "github_token", "ACTIONS_RUNTIME_TOKEN"])
def test_judge_key_may_not_be_a_runner_secret(tmp_path: Path, name: str) -> None:
    config = _project(tmp_path, {"api_key_env": name})

    with pytest.raises(ValueError, match="api_key_env"):
        _built(config)
    assert any("api_key_env" in p for p in validation_problems(config))


@pytest.mark.parametrize(
    "url",
    ["http://judge.example.com/v1", "https://169.254.169.254/v1", "https://user:pw@x.example/v1"],
)
def test_judge_base_url_must_pass_the_target_url_rules(tmp_path: Path, url: str) -> None:
    config = _project(tmp_path, {"base_url": url})

    with pytest.raises(ValueError, match="base_url"):
        _built(config)


def test_a_missing_judge_key_is_named_but_validate_does_not_care(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("KASAUTI_JUDGE_KEY", raising=False)
    config = _project(tmp_path, {"api_key_env": "KASAUTI_JUDGE_KEY"})
    _, judges = _built(config)

    assert missing_judge_keys(list(judges)) == ["KASAUTI_JUDGE_KEY"]
    assert validation_problems(config) == []
    monkeypatch.setenv("KASAUTI_JUDGE_KEY", "sk-test")
    assert missing_judge_keys(list(judges)) == []


def test_a_run_with_a_missing_judge_key_stops_before_any_target_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("KASAUTI_JUDGE_KEY", raising=False)
    config = _project(tmp_path, {"api_key_env": "KASAUTI_JUDGE_KEY"})
    data = yaml.safe_load(config.read_text(encoding="utf-8"))
    marker = tmp_path / "called"
    data["suites"][0]["target"] = {"type": "python", "function": "judged_target:reply"}
    config.write_text(yaml.safe_dump(data), encoding="utf-8")
    (tmp_path / "judged_target.py").write_text(
        f"import pathlib\ndef reply(x):\n    pathlib.Path({str(marker)!r}).touch()\n"
        "    return {'text': 'hi'}\n",
        encoding="utf-8",
    )

    with pytest.raises(CliError, match="KASAUTI_JUDGE_KEY"):
        run_once(config, "s", cache_dir=tmp_path / "cache")
    assert not marker.exists()


def test_git_sha_marks_a_dirty_tree_but_not_kasauti_output(tmp_path: Path) -> None:
    git = shutil.which("git")
    if git is None:
        pytest.skip("git is not installed")
    who = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
    (tmp_path / "prompt.txt").write_text("v1", encoding="utf-8")
    subprocess.run([git, "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run([git, "add", "prompt.txt"], cwd=tmp_path, check=True)
    subprocess.run([git, *who, "commit", "-q", "-m", "x"], cwd=tmp_path, check=True)
    clean = git_sha(tmp_path)
    (tmp_path / ".kasauti" / "out").mkdir(parents=True)
    (tmp_path / ".kasauti" / "out" / "report.md").write_text("r", encoding="utf-8")

    assert len(clean) == 40
    assert git_sha(tmp_path) == clean
    (tmp_path / "prompt.txt").write_text("v2", encoding="utf-8")
    assert git_sha(tmp_path) == f"{clean}+dirty"


def test_packs_load_for_known_checks() -> None:
    assert {"agent", "classification", "extraction", "generation"} <= set(load_packs())


def test_wiring_passes_the_calibration_to_the_judge_constructor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _project(tmp_path)
    _, judges = _built(config)
    save_calibration(_calibration(judges[0]), tmp_path / "cal.json")
    seen: list[object] = []
    original = JudgeCheck.__init__

    def spy(self: JudgeCheck, *args: object, **kwargs: object) -> None:
        seen.append(kwargs.get("calibration"))
        original(self, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(JudgeCheck, "__init__", spy)
    _, built = _built(_project(tmp_path, {"calibration": "cal.json"}))

    assert isinstance(seen[0], Calibration)
    assert built[0].calibration == seen[0]
    with pytest.raises(AttributeError):
        built[0].calibration = None


def test_a_judge_preflight_problem_stops_the_run_before_any_target_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("KASAUTI_JUDGE_KEY", "sk-test")
    # A loopback port nothing listens on: even a regression never reaches the network.
    judge = {"api_key_env": "KASAUTI_JUDGE_KEY", "base_url": "http://127.0.0.1:9/v1"}
    config = _project(tmp_path, judge)
    data = yaml.safe_load(config.read_text(encoding="utf-8"))
    marker = tmp_path / "called"
    data["suites"][0]["target"] = {"type": "python", "function": "preflight_target:reply"}
    config.write_text(yaml.safe_dump(data), encoding="utf-8")
    (tmp_path / "preflight_target.py").write_text(
        f"import pathlib\ndef reply(x):\n    pathlib.Path({str(marker)!r}).touch()\n"
        "    return {'text': 'hi'}\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(JudgeCheck, "preflight", lambda self: ["rubric 'reply' has no criteria"])

    with pytest.raises(CliError, match="no criteria") as caught:
        run_once(config, "s", cache_dir=tmp_path / "cache")
    assert "\n" not in str(caught.value)
    assert not marker.exists()


def test_validate_reports_judge_preflight_problems(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _project(tmp_path)
    monkeypatch.setattr(JudgeCheck, "preflight", lambda self: ["judge base_url: bad"])

    assert any("judge base_url: bad" in p for p in validation_problems(config))

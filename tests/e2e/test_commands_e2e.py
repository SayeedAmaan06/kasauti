"""The other commands end to end: run, replay, compare, init, validate, perturb, power, audit."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml
from e2e_helpers import Toy, assert_no_leak, invoke, run_line

from kasauti.models import EXIT_ERROR, EXIT_FAIL, EXIT_OK, RunResult

PACKS = ("agent", "classification", "extraction", "generation")


def _run(toy: Toy, out: Path, *extra: str):
    return invoke("run", "--config", str(toy.config), "--suite", "toy", "--out", str(out), *extra)


def test_replay_after_a_recorded_run_needs_no_network(
    toy: Toy, tmp_path: Path, no_network: list[Any]
) -> None:
    first = _run(toy, tmp_path / "first.json")
    calls = toy.calls()

    replay = _run(toy, tmp_path / "replay.json", "--replay")

    assert first.exit_code == EXIT_OK
    assert replay.exit_code == EXIT_OK, replay.stderr
    assert toy.calls() == calls == 42
    assert no_network == []
    run = RunResult.model_validate_json((tmp_path / "replay.json").read_text(encoding="utf-8"))
    assert all(o.cached for o in run.outputs)
    cmp = tmp_path / "cmp.json"
    compared = invoke(
        "compare",
        "--config",
        str(toy.config),
        "--base",
        str(tmp_path / "first.json"),
        "--head",
        str(tmp_path / "replay.json"),
        "--out",
        str(cmp),
    )
    assert compared.exit_code == EXIT_OK
    assert invoke("gate", "--comparison", str(cmp)).exit_code == EXIT_OK


def test_replay_with_a_cold_cache_is_an_error(toy: Toy, tmp_path: Path) -> None:
    result = _run(toy, tmp_path / "r.json", "--replay")

    assert result.exit_code == EXIT_ERROR
    assert toy.calls() == 0


def test_run_records_manifest_and_clusters(toy: Toy, tmp_path: Path) -> None:
    result = _run(toy, tmp_path / "r.json", "--trials", "2")

    run = RunResult.model_validate_json((tmp_path / "r.json").read_text(encoding="utf-8"))
    assert result.exit_code == EXIT_OK
    assert run.manifest.trials == 2
    assert run.manifest.suite == "toy"
    assert len(run.manifest.target_fingerprint) == 64
    assert run.manifest.git_sha
    assert len(run.outputs) == 84
    assert_no_leak(result)


def test_a_custom_cache_dir_is_used(toy: Toy, tmp_path: Path) -> None:
    cache = tmp_path / "elsewhere-cache"

    result = _run(toy, tmp_path / "r.json", "--cache-dir", str(cache))

    assert result.exit_code == EXIT_OK
    assert len(list(cache.glob("*.json"))) == 42


def test_an_unchecked_safety_case_exits_2(toy: Toy, tmp_path: Path) -> None:
    suite = toy.suite()
    suite["checks"] = [c for c in suite["checks"] if c["check"] != "must_not_claim"]
    toy.write_suite(suite)

    run = _run(toy, tmp_path / "r.json")
    validate = invoke("validate", "--config", str(toy.config))

    assert run.exit_code == EXIT_ERROR
    assert "s001" in run.stderr
    assert toy.calls() == 0
    assert validate.exit_code == EXIT_ERROR
    assert "s001" in validate.stdout


def test_an_unknown_suite_is_one_clear_line(toy: Toy, tmp_path: Path) -> None:
    result = invoke(
        "run", "--config", str(toy.config), "--suite", "nope", "--out", str(tmp_path / "r")
    )

    assert result.exit_code == EXIT_ERROR
    assert result.stderr.count("\n") == 1
    assert "nope" in result.stderr


def test_a_bad_config_names_file_and_line(toy: Toy) -> None:
    toy.edit(trials=0)

    result = invoke("validate", "--config", str(toy.config))

    assert result.exit_code == EXIT_ERROR
    assert "kasauti.yaml:" in result.stdout + result.stderr


@pytest.mark.parametrize("pack", PACKS)
def test_init_then_validate_then_a_green_run(pack: str, tmp_path: Path) -> None:
    project = tmp_path / pack
    init = invoke("init", "--pack", pack, "--dir", str(project))
    config = project / "kasauti.yaml"

    validate = invoke("validate", "--config", str(config))

    assert init.exit_code == EXIT_OK, init.stderr
    assert validate.exit_code == EXIT_OK, validate.stdout + validate.stderr
    data = yaml.safe_load(config.read_text(encoding="utf-8"))
    suite = data["suites"][0]
    suite["target"]["run"] = run_line(script="target.py")
    config.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8", newline="\n")
    run_file = tmp_path / f"{pack}.json"
    run = invoke("run", "--config", str(config), "--suite", suite["name"], "--out", str(run_file))
    assert run.exit_code == EXIT_OK, run.stderr
    cmp = tmp_path / f"{pack}.cmp.json"
    invoke(
        "compare",
        "--config",
        str(config),
        "--base",
        str(run_file),
        "--head",
        str(run_file),
        "--out",
        str(cmp),
    )
    gate = invoke("gate", "--comparison", str(cmp))
    assert gate.exit_code == EXIT_OK, gate.stdout


def test_init_refuses_to_overwrite(tmp_path: Path) -> None:
    (tmp_path / "kasauti.yaml").write_text("keep me", encoding="utf-8")

    result = invoke("init", "--pack", "classification", "--dir", str(tmp_path))

    assert result.exit_code == EXIT_ERROR
    assert (tmp_path / "kasauti.yaml").read_text(encoding="utf-8") == "keep me"
    assert not (tmp_path / "target.py").exists()


def test_init_names_an_unknown_pack(tmp_path: Path) -> None:
    result = invoke("init", "--pack", "clasification", "--dir", str(tmp_path))

    assert result.exit_code == EXIT_ERROR
    assert "classification" in result.stderr


def test_perturb_writes_derived_cases(tmp_path: Path) -> None:
    project = tmp_path / "gen"
    invoke("init", "--pack", "generation", "--dir", str(project))
    out = project / "cases.inv.jsonl"

    result = invoke(
        "perturb",
        "--config",
        str(project / "kasauti.yaml"),
        "--suite",
        "replies",
        "--ops",
        "typos,polite_prefix",
        "--out",
        str(out),
        "--seed",
        "3",
    )

    assert result.exit_code == EXIT_OK, result.stderr
    rows = [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines()]
    assert rows
    assert all("~" in r["id"] and r["derived_from"] for r in rows)
    assert {r["id"].split("~")[1] for r in rows} <= {"typos", "polite_prefix"}
    assert_no_leak(result)


def test_perturb_refuses_an_unknown_op(toy: Toy, tmp_path: Path) -> None:
    result = invoke(
        "perturb",
        "--config",
        str(toy.config),
        "--suite",
        "toy",
        "--ops",
        "nonsense",
        "--out",
        str(tmp_path / "x.jsonl"),
    )

    assert result.exit_code == EXIT_ERROR
    assert "nonsense" in result.stderr


def test_perturb_needs_ops_from_somewhere(toy: Toy, tmp_path: Path) -> None:
    result = invoke(
        "perturb", "--config", str(toy.config), "--suite", "toy", "--out", str(tmp_path / "x")
    )

    assert result.exit_code == EXIT_ERROR


def test_power_prints_detectable_drops(toy: Toy, tmp_path: Path) -> None:
    plain = invoke("power", "--config", str(toy.config), "--suite", "toy")
    _run(toy, tmp_path / "r.json", "--trials", "2")
    from_run = invoke(
        "power", "--config", str(toy.config), "--suite", "toy", "--run", str(tmp_path / "r.json")
    )

    assert plain.exit_code == EXIT_OK
    assert "answer" in plain.stdout
    assert "0.05" in plain.stdout
    assert "0.20" in plain.stdout
    assert from_run.exit_code == EXIT_OK
    assert "answer" in from_run.stdout


def test_audit_from_a_run_file(toy: Toy, tmp_path: Path) -> None:
    _run(toy, tmp_path / "r.json")

    result = invoke(
        "audit", "--config", str(toy.config), "--suite", "toy", "--run", str(tmp_path / "r.json")
    )

    assert result.exit_code == EXIT_OK
    assert "Kasauti suite audit" in result.stdout
    assert "sound" in result.stdout
    assert_no_leak(result)


def test_audit_runs_the_suite_without_a_run_file(toy: Toy) -> None:
    result = invoke("audit", "--config", str(toy.config), "--suite", "toy", "--seed", "1")

    assert "Kasauti suite audit" in result.stdout
    assert toy.calls() == 42


def test_audit_exits_1_when_the_suite_is_broken(toy: Toy, tmp_path: Path) -> None:
    # Only the safety check: a do-nothing target passes every quality result... there are none,
    # so add a check every output passes, which no floor guards.
    suite = toy.suite()
    suite["checks"].append({"check": "must_not_claim", "patterns": ["zzz"], "metric": "always"})
    suite["checks"] = [c for c in suite["checks"] if c["check"] != "equals"]
    suite["gate"] = {}
    toy.write_suite(suite)
    _run(toy, tmp_path / "r.json")

    result = invoke(
        "audit", "--config", str(toy.config), "--suite", "toy", "--run", str(tmp_path / "r.json")
    )

    assert result.exit_code == EXIT_FAIL
    assert "broken" in result.stdout


def test_python_dash_m_kasauti_works(toy: Toy) -> None:
    done = subprocess.run(
        [sys.executable, "-m", "kasauti", "validate", "--config", str(toy.config)],
        capture_output=True,
        text=True,
        check=False,
    )

    assert done.returncode == EXIT_OK, done.stderr
    assert "Traceback" not in done.stderr


def test_verbose_flag_is_accepted(toy: Toy) -> None:
    result = invoke("-v", "validate", "--config", str(toy.config))

    assert result.exit_code == EXIT_OK

"""The committed derived cases, cache, run files and results match what produces them."""

from __future__ import annotations

import json
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from example_helpers import EXAMPLE, ROOT, cli

from kasauti.cache import cache_key
from kasauti.files import read_run
from kasauti.manifest import cache_fingerprint
from kasauti.models import CaseOutput, RunResult, SuiteConfig
from kasauti.wiring import config_root, find_suite, load_project, load_suite_cases

SUITE = "invoices"


def _suite_with(demo: ModuleType, regress: tuple[str, ...]) -> SuiteConfig:
    config, _ = load_project(EXAMPLE / "kasauti.yaml")
    suite = find_suite(config, SUITE)
    run_line = demo.run_line(regress).removeprefix("run: ")
    target = suite.target.model_copy(update={"run": run_line})
    return suite.model_copy(update={"target": target})


def _expected_entries(
    demo: ModuleType, extractor: ModuleType
) -> dict[str, tuple[str, dict[str, Any]]]:
    """Cache file name to the output the extractor gives, for every recorded variant."""
    root = config_root(EXAMPLE / "kasauti.yaml")
    variants = [((), ("dev", "holdout")), *[(r, ("dev",)) for r in demo.REGRESSIONS]]
    entries: dict[str, tuple[str, dict[str, Any]]] = {}
    for regress, splits in variants:
        suite = _suite_with(demo, regress)
        fingerprint = cache_fingerprint(suite, root)
        for split in splits:
            for case in load_suite_cases(suite, root, split).all:
                output = extractor.extract(case.input["text"], frozenset(regress))
                entries[f"{cache_key(fingerprint, case, 0)}.json"] = (case.id, output)
    return entries


def test_recorded_cache_matches_the_generator(demo: ModuleType, extractor: ModuleType) -> None:
    expected = _expected_entries(demo, extractor)
    recorded = EXAMPLE / "recorded"
    assert sorted(p.name for p in recorded.iterdir()) == sorted(expected)
    for name, (case_id, output) in expected.items():
        out = CaseOutput.model_validate_json((recorded / name).read_text(encoding="utf-8"))
        assert out.error is None
        assert (out.case_id, out.output) == (case_id, output)


def test_derived_cases_match_a_fresh_perturb(
    demo: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    copy = demo.make_copy(tmp_path / "example")
    (copy / "cases.inv.jsonl").unlink()
    done = cli(["perturb", "--suite", SUITE, "--out", "cases.inv.jsonl"], copy, monkeypatch)
    assert done.exit_code == 0, done.output
    fresh = (copy / "cases.inv.jsonl").read_text(encoding="utf-8")
    assert fresh == (EXAMPLE / "cases.inv.jsonl").read_text(encoding="utf-8")


def _same_results(a: RunResult, b: RunResult) -> None:
    assert a.manifest.cases_hash == b.manifest.cases_hash
    assert a.manifest.target_fingerprint == b.manifest.target_fingerprint
    assert a.outputs == b.outputs
    assert a.scores == b.scores
    assert a.clusters == b.clusters


@pytest.mark.parametrize("split", ["dev", "holdout"])
def test_committed_runs_match_a_replay(
    demo: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, split: str
) -> None:
    copy = demo.make_copy(tmp_path / "example")
    args = ["run", "--suite", SUITE, "--split", split, "--out", "run.json"]
    done = cli([*args, "--replay", "--cache-dir", "recorded"], copy, monkeypatch)
    assert done.exit_code == 0, done.output
    _same_results(
        read_run(copy / "run.json"), read_run(EXAMPLE / "runs" / f"baseline-{split}.json")
    )


def test_committed_comparisons_name_their_metric() -> None:
    expected = {"dates": "date:", "total": "total:", "gstin": "safety: safe-no-gstin-1"}
    for name, reason in expected.items():
        cmp = json.loads((EXAMPLE / "runs" / name / "cmp.json").read_text(encoding="utf-8"))
        head = read_run(EXAMPLE / "runs" / name / "head.json")
        assert cmp["suite"] == SUITE
        assert head.manifest.target_fingerprint == cmp["manifests"]["head"]["target_fingerprint"]
        assert any(reason in line for line in _reasons(cmp))


def _reasons(cmp: dict[str, object]) -> list[str]:
    comparison = cmp["comparison"]
    assert isinstance(comparison, dict)
    deltas = comparison["deltas"]
    assert isinstance(deltas, list)
    failures = comparison["safety_failures"]
    assert isinstance(failures, list)
    flipped = [f"{d['metric']}:" for d in deltas if d["head"] < d["base"]]
    return [*flipped, *(f"safety: {f}" for f in failures)]


def test_results_are_built_from_the_run_files(build_results: ModuleType) -> None:
    page = (ROOT / "docs" / "results.md").read_text(encoding="utf-8")
    assert page == build_results.results_page()
    assert "**The data is synthetic.**" in page
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert readme == build_results.readme_with_results(readme, build_results.results_body())
    assert build_results.main(["--check"]) == 0


def test_results_check_fails_on_drift(build_results: ModuleType) -> None:
    readme = "intro\n" + build_results.START + "\nold numbers\n" + build_results.END + "\n"
    rebuilt = build_results.readme_with_results(readme, "new\n")
    assert "old numbers" not in rebuilt
    assert rebuilt.startswith("intro\n")
    with pytest.raises(ValueError, match="markers"):
        build_results.readme_with_results("no markers", "x")


def test_metric_rows_use_wilson_for_binary_only(build_results: ModuleType) -> None:
    rows = {
        r.metric: r
        for r in build_results.metric_rows(read_run(EXAMPLE / "runs" / "baseline-dev.json"))
    }
    assert rows["date"].n == 30
    assert rows["date"].interval is not None
    assert rows["date"].interval[1] == pytest.approx(1.0)
    assert rows["items"].interval is None

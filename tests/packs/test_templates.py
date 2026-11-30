"""Every pack template is a complete suite that validates and runs green on its toy target."""

from __future__ import annotations

import random
import shlex
import shutil
import sys
from pathlib import Path

import pytest

from kasauti.checks.registry import CHECKS, build_check
from kasauti.checks.scoring import score_outputs
from kasauti.config import check_config, load_config
from kasauti.loader import load_cases
from kasauti.packs.registry import get_pack
from kasauti.runner import run_suite
from kasauti.targets.factory import make_target

PACKS = ("extraction", "classification", "generation", "agent")
TEMPLATE_FILES = ("kasauti.yaml", "cases.jsonl", "target.py", "README.md")


def _copy_template(name: str, tmp_path: Path) -> Path:
    root = tmp_path / name
    shutil.copytree(get_pack(name).template(), root)
    return root


def _known_checks(name: str) -> set[str]:
    return set(CHECKS) | set(get_pack(name).checks())


@pytest.mark.parametrize("name", PACKS)
def test_template_has_every_file(name: str) -> None:
    template = get_pack(name).template()
    for file in TEMPLATE_FILES:
        assert (template / file).is_file(), f"{name} template lacks {file}"


@pytest.mark.parametrize("name", PACKS)
def test_template_validates_with_pack_checks_known(name: str, tmp_path: Path) -> None:
    root = _copy_template(name, tmp_path)
    known = _known_checks(name)
    config = load_config(root / "kasauti.yaml", known_checks=known)
    assert check_config(config, root, known_checks=known) == []
    assert all(suite.pack == name for suite in config.suites)


@pytest.mark.parametrize("name", PACKS)
def test_template_cases_cover_safety_and_both_splits(name: str, tmp_path: Path) -> None:
    root = _copy_template(name, tmp_path)
    suite = load_config(root / "kasauti.yaml").suites[0]
    cases = load_cases(root / suite.cases, split=None)
    assert 8 <= len(cases) <= 14
    assert {c.tier for c in cases} == {"quality", "safety"}
    assert {c.split for c in cases} == {"dev", "holdout"}


@pytest.mark.parametrize("name", PACKS)
async def test_template_runs_green_on_its_toy_target(name: str, tmp_path: Path) -> None:
    root = _copy_template(name, tmp_path)
    pack = get_pack(name)
    suite = load_config(root / "kasauti.yaml", known_checks=_known_checks(name)).suites[0]
    assert suite.target.type == "command"
    assert suite.target.run is not None
    argv = shlex.split(suite.target.run)
    assert argv[0] == "python"
    # The template says ``python``; run it with this interpreter so the test does not
    # depend on what PATH holds.
    run = " ".join([shlex.quote(Path(sys.executable).as_posix()), *argv[1:]])
    spec = suite.target.model_copy(update={"run": run})
    target = make_target(spec, root)
    cases = load_cases(root / suite.cases, split=None)
    try:
        outputs = await run_suite(
            suite, cases, target, trials=1, concurrency=4, cache=None, replay=False
        )
    finally:
        await target.aclose()
    assert [o.error for o in outputs] == [None] * len(cases)
    checks = [build_check(s, extra=pack.checks()) for s in suite.checks]
    scores = await score_outputs(cases, outputs, checks)
    for score in scores:
        assert score.results, f"{name}: no check applied to case {score.case_id}"
        failed = [(r.check, r.detail, r.error) for r in score.results if not r.passed]
        assert failed == [], f"{name}: case {score.case_id} failed {failed}"
    # Every planted fault the pack ships is caught by its own template's checks.
    for mutator_name, mutator in pack.mutators().items():
        rng = random.Random(0)
        mutated = [mutator.apply(o, rng) for o in outputs]
        assert mutated != outputs, f"{name}: {mutator_name} changed nothing"
        caught = await score_outputs(cases, mutated, checks)
        assert any(not r.passed for s in caught for r in s.results), (
            f"{name}: the template does not catch {mutator_name}"
        )

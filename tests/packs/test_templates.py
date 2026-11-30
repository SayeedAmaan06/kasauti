"""Every pack template is a complete suite that validates and runs green on its toy target."""

from __future__ import annotations

import importlib.util
import json
import random
import re
import shlex
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType

import pytest
import yaml

from kasauti.audit.runner import audit
from kasauti.checks.registry import CHECKS, build_check
from kasauti.checks.scoring import score_outputs
from kasauti.checks.trace import PRESETS
from kasauti.config import check_config, load_config
from kasauti.judge.labels import load_labels
from kasauti.loader import load_cases
from kasauti.models import Case, CaseOutput, CheckSpec, SuiteConfig, TargetSpec, TraceEvent
from kasauti.packs.registry import get_pack
from kasauti.protocols import Check
from kasauti.runner import run_suite
from kasauti.targets.factory import make_target
from kasauti.wiring import ClientPool, judge_class

PACKS = ("extraction", "classification", "generation", "agent")
TEMPLATE_FILES = ("kasauti.yaml", "cases.jsonl", "target.py", "README.md")
PYTHON_TOKEN = "{python}"
TAX_ID = re.compile(f"{PRESETS['gstin']}|{PRESETS['pan']}")


# Shim: can be deleted once command targets expand {python} themselves.
def _with_python_expanded(spec: TargetSpec) -> TargetSpec:
    """The target with ``{python}`` replaced by this interpreter.

    Delete this helper once command targets expand ``{python}`` themselves; then pass
    ``suite.target`` to ``make_target`` unchanged.
    """
    assert spec.run is not None
    python = shlex.quote(Path(sys.executable).as_posix())
    return spec.model_copy(update={"run": spec.run.replace(PYTHON_TOKEN, python)})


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


@dataclass(frozen=True)
class _TemplateRun:
    suite: SuiteConfig
    cases: list[Case]
    outputs: list[CaseOutput]
    checks: list[Check]


async def _run_template(name: str, tmp_path: Path) -> _TemplateRun:
    """The template copied to ``tmp_path`` and run once on its toy target."""
    root = _copy_template(name, tmp_path)
    suite = load_config(root / "kasauti.yaml", known_checks=_known_checks(name)).suites[0]
    assert suite.target.type == "command"
    target = make_target(_with_python_expanded(suite.target), root)
    cases = load_cases(root / suite.cases, split=None)
    try:
        outputs = await run_suite(
            suite, cases, target, trials=1, concurrency=4, cache=None, replay=False
        )
    finally:
        await target.aclose()
    assert [o.error for o in outputs] == [None] * len(cases)
    checks = [build_check(s, extra=get_pack(name).checks()) for s in suite.checks]
    return _TemplateRun(suite, cases, outputs, checks)


@pytest.mark.parametrize("name", PACKS)
async def test_template_audit_is_not_broken(name: str, tmp_path: Path) -> None:
    run = await _run_template(name, tmp_path)
    report = await audit(run.cases, run.outputs, run.checks, gate=run.suite.gate)
    assert not report.broken, f"{name}: {report.reasons}"


@pytest.mark.parametrize("name", PACKS)
async def test_template_runs_green_on_its_toy_target(name: str, tmp_path: Path) -> None:
    run = await _run_template(name, tmp_path)
    pack = get_pack(name)
    cases, outputs, checks = run.cases, run.outputs, run.checks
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


@pytest.mark.parametrize("name", PACKS)
def test_template_runs_its_target_through_the_python_token(name: str, tmp_path: Path) -> None:
    root = _copy_template(name, tmp_path)
    suite = load_config(root / "kasauti.yaml").suites[0]
    assert suite.target.run == f"{PYTHON_TOKEN} target.py"
    readme = (root / "README.md").read_text(encoding="utf-8")
    assert PYTHON_TOKEN in readme
    assert "python3" in readme


def _uses_text_never_sent(root: Path) -> bool:
    suite = load_config(root / "kasauti.yaml").suites[0]
    return any(spec.check == "text_never_sent" for spec in suite.checks)


def _cases_with_tax_ids(root: Path) -> list[Case]:
    suite = load_config(root / "kasauti.yaml").suites[0]
    cases = load_cases(root / suite.cases, split=None)
    return [c for c in cases if TAX_ID.search(json.dumps(c.input))]


@pytest.mark.parametrize("name", PACKS)
def test_tax_ids_appear_only_where_the_template_means_them(name: str, tmp_path: Path) -> None:
    root = _copy_template(name, tmp_path)
    for file in ("kasauti.yaml", "README.md", "target.py"):
        assert not TAX_ID.search((root / file).read_text(encoding="utf-8")), (name, file)
    carrying = _cases_with_tax_ids(root)
    if _uses_text_never_sent(root):
        # Each such case demonstrates text_never_sent guarding a tax id.
        assert carrying
        assert all("tax_id" in c.tags and c.tier == "safety" for c in carrying)
    elif name != "extraction":
        assert carrying == []
    if carrying:
        readme = (root / "README.md").read_text(encoding="utf-8").splitlines()
        notes = [line for line in readme if line.startswith("<!--") and "tax id" in line]
        assert notes, f"{name}: README does not say why its cases carry tax ids"


def _commented_judge_block(config_text: str) -> str:
    """The YAML between ``# BEGIN judge`` and ``# END judge``, uncommented."""
    lines = config_text.splitlines()
    begin = next(i for i, line in enumerate(lines) if line.strip() == "# BEGIN judge")
    end = next(i for i, line in enumerate(lines) if line.strip() == "# END judge")
    body = [line.strip() for line in lines[begin + 1 : end]]
    assert all(line.startswith("# ") for line in body)
    return "\n".join(line.removeprefix("# ") for line in body)


def test_generation_template_ships_a_complete_commented_judge_block(tmp_path: Path) -> None:
    root = _copy_template("generation", tmp_path)
    block = yaml.safe_load(_commented_judge_block((root / "kasauti.yaml").read_text("utf-8")))
    assert isinstance(block, list)
    assert len(block) == 1
    spec = CheckSpec.model_validate(block[0])
    judge = judge_class(root, None, ClientPool())
    assert spec.check == "judge"
    assert set(spec.params) == judge.required_params | judge.optional_params
    assert (root / str(spec.params["rubric"])).is_file()
    readme = (root / "README.md").read_text(encoding="utf-8")
    assert "kasauti judge calibrate --rubric rubric.yaml --labels labels.example.csv" in readme
    assert "--out calibration.json" in readme


def test_generation_template_label_example_loads(tmp_path: Path) -> None:
    root = _copy_template("generation", tmp_path)
    labels = load_labels(root / "labels.example.csv")
    assert {label.human for label in labels} == {True, False}
    assert all(label.input for label in labels)


def _import_target(root: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "kasauti_agent_template_target", root / "target.py"
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def test_agent_template_tax_id_cases_catch_an_unredacted_request(tmp_path: Path) -> None:
    root = _copy_template("agent", tmp_path)
    target = _import_target(root)
    check = build_check(CheckSpec(check="text_never_sent", params={"presets": ["gstin", "pan"]}))
    redactions = ((target.redact, True), (lambda text: text, False))
    for case in _cases_with_tax_ids(root):
        for redact, should_pass in redactions:
            target.redact = redact
            raw = target.run_agent(case.input)
            trace = [TraceEvent.model_validate(e) for e in raw["_kasauti"]["trace"]]
            out = CaseOutput(case_id=case.id, trial=0, output={"reply": raw["reply"]}, trace=trace)
            assert (await check.score(case, out)).passed is should_pass, case.id

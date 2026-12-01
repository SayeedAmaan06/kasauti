"""The setup and study commands: ``init``, ``validate`` and ``power``."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

import typer

from kasauti import aggregate, commands_suite
from kasauti.commands_base import guarded
from kasauti.compare import DETECT_POWER, judge_scale, planned_detectable_drop
from kasauti.config import ConfigError, check_config, load_config
from kasauti.files import CliError, read_run
from kasauti.judge.check import JudgeCheck
from kasauti.loader import CaseFileError
from kasauti.manifest import calibration_matches
from kasauti.models import (
    EXIT_ERROR,
    LOWER_IS_BETTER,
    Calibration,
    Case,
    GateSpec,
    RunResult,
    SuiteConfig,
)
from kasauti.packs.registry import get_pack, load_packs
from kasauti.protocols import Check, Pack
from kasauti.wiring import (
    ClientPool,
    build_checks,
    config_root,
    find_suite,
    judge_preflight_problems,
    known_checks,
    load_project,
    load_suite_cases,
    resolve,
    unchecked_safety,
)

ConfigOpt = Annotated[Path, typer.Option("--config", help="Path to kasauti.yaml.")]
DEFAULT_CONFIG = Path("kasauti.yaml")
DEFAULT_DISCORDANCE = (0.05, 0.10, 0.20)
# Largest discordance passed on: the power model needs a rate below 1.
MAX_DISCORDANCE = 0.99


# --------------------------------------------------------------------------
# init
# --------------------------------------------------------------------------


def _template_files(template: Path) -> list[Path]:
    return sorted(f for f in template.rglob("*") if f.is_file() and "__pycache__" not in f.parts)


@guarded
def init(
    *,
    pack: Annotated[str, typer.Option("--pack", help="Pack whose starter suite to copy.")],
    directory: Annotated[Path, typer.Option("--dir", help="Where to write it.")] = Path("."),
    config: ConfigOpt = DEFAULT_CONFIG,  # frozen flag: init writes the template's own config
) -> None:
    """Copy a pack's starter suite. Refuses to overwrite any existing file."""
    template = get_pack(pack).template()
    pairs = [(f, directory / f.relative_to(template)) for f in _template_files(template)]
    existing = [str(dst) for _, dst in pairs if dst.exists()]
    if existing:
        raise CliError(f"refusing to overwrite existing file(s): {', '.join(existing)}")
    for src, dst in pairs:
        dst.parent.mkdir(parents=True, exist_ok=True)
        with dst.open("xb") as handle:
            handle.write(src.read_bytes())
        typer.echo(f"wrote {dst}")
    typer.echo(f"next: kasauti validate --config {directory / 'kasauti.yaml'}")


# --------------------------------------------------------------------------
# validate
# --------------------------------------------------------------------------


def judge_checks(checks: list[Check]) -> list[JudgeCheck]:
    return [c for c in checks if isinstance(c, JudgeCheck)]


def _judge_problems(checks: list[Check]) -> list[str]:
    """Each judge's ``preflight`` problems, and calibrations that will be ignored."""
    problems = judge_preflight_problems(checks)
    for check in judge_checks(checks):
        cal = check.calibration
        if cal is not None and not calibration_matches(cal, check):
            problems.append(
                f"check {check.name!r} (metric {check.metric!r}): the calibration was measured "
                "for another rubric, model or threshold; it will be ignored"
            )
    return problems


def _files_exist(suite: SuiteConfig, root: Path) -> bool:
    paths = [suite.cases] + ([suite.invariance.cases] if suite.invariance else [])
    return all(resolve(root, p).is_file() for p in paths)


def _suite_problems(suite: SuiteConfig, root: Path, packs: dict[str, Pack]) -> list[str]:
    """Problems ``check_config`` cannot see: cases, checks, safety coverage, judge files."""
    try:
        checks = build_checks(suite, root, packs, ClientPool())
    except ValueError as exc:
        return [str(exc)]
    problems = _judge_problems(checks)
    if not _files_exist(suite, root):
        return problems  # check_config already names the missing file
    try:
        loaded = load_suite_cases(suite, root, None)
    except CaseFileError as exc:
        return [*problems, str(exc)]
    unchecked = unchecked_safety(loaded.cases, checks)
    if unchecked:
        problems.append(
            f"suite {suite.name!r}: no check applies to safety case(s) {', '.join(unchecked)}"
        )
    return problems


def validation_problems(config_path: Path) -> list[str]:
    """Every static problem in the project, one line each."""
    packs = load_packs()
    known = known_checks(packs)
    try:
        config = load_config(config_path, known_checks=known)
    except ConfigError as exc:
        return str(exc).splitlines()
    root = config_root(config_path)
    problems = [f"{config_path}: {p}" for p in check_config(config, root, known_checks=known)]
    for suite in config.suites:
        problems += _suite_problems(suite, root, packs)
    return problems


@guarded
def validate(config: ConfigOpt = DEFAULT_CONFIG) -> None:
    """Check the config, cases, checks, rubrics and calibrations without calling anything."""
    problems = validation_problems(config)
    for problem in problems:
        typer.echo(f"problem: {problem}")
    if problems:
        typer.echo(f"{len(problems)} problem(s) found")
        raise typer.Exit(EXIT_ERROR)
    typer.echo(f"{config}: valid")


# --------------------------------------------------------------------------
# power
# --------------------------------------------------------------------------


def _units(cases: list[Case]) -> int:
    return len({c.cluster or f"case:{c.id}" for c in cases if c.tier == "quality"})


def trial_discordance(run: RunResult, metric: str) -> float | None:
    """How often two trials of one case disagree on ``metric``; None with one trial."""
    trials = run.manifest.trials
    if trials < 2:
        return None
    outcomes = aggregate.trial_outcomes(run, metric, trials)
    if not outcomes:
        return None
    rates = []
    for trial in outcomes:
        k, passed = len(trial), sum(trial)
        rates.append(2 * passed * (k - passed) / (k * (k - 1)))
    return sum(rates) / len(rates)


@dataclass(frozen=True)
class _Rule:
    """What the gate's drop rule needs to know about one metric, besides the data."""

    gate: GateSpec
    metric: str
    judge: JudgeCheck | None = None

    @property
    def calibration(self) -> Calibration | None:
        if self.judge is None or self.judge.calibration is None:
            return None
        cal = self.judge.calibration
        return cal if calibration_matches(cal, self.judge) else None

    def describe(self) -> str:
        tolerance = max(0.0, self.gate.metrics[self.metric].max_drop or 0.0)
        text = f"max_drop {tolerance:g}"
        if self.judge is None:
            return text
        if self.calibration is not None and judge_scale(self.calibration) != 1.0:
            text += f", judge-corrected (1/J {judge_scale(self.calibration):.2f})"
        if not self.judge.can_block:
            text += ", capped at warn: its judge is not calibrated to block"
        return text


def _drop_line(n: int, discordance: float, rule: _Rule) -> str:
    """The detectable drop the gate itself would print: ``compare.planned_detectable_drop``."""
    drop = planned_detectable_drop(
        n, min(discordance, MAX_DISCORDANCE), rule.gate, rule.metric, calibration=rule.calibration
    )
    shown = "none: the suite is too small" if drop is None else f"{drop:.3f}"
    return f"discordance {discordance:.2f}: smallest detectable drop {shown}"


def _metric_lines(n: int, run: RunResult | None, rule: _Rule) -> list[str]:
    metric = rule.metric
    measured = trial_discordance(run, metric) if run is not None else None
    if run is not None:
        judge = metric in run.manifest.judge_metrics
        values = aggregate.metric_case_values(run, metric, judge=judge)
        n = len(aggregate.to_units(values, run.clusters)) or n
    lines = [f"{metric}: {n} unit(s), {rule.describe()}"]
    if measured is not None:
        return [*lines, f"  {_drop_line(n, measured, rule)} (measured across trials)"]
    if run is not None:
        lines.append("  the run has one trial, so discordance is not measured; assumed values:")
    return lines + [f"  {_drop_line(n, d, rule)}" for d in DEFAULT_DISCORDANCE]


@guarded
def power(
    *,
    suite: Annotated[str, typer.Option("--suite", help="Suite name in the config.")],
    run: Annotated[Path | None, typer.Option("--run", help="A run file to measure.")] = None,
    config: ConfigOpt = DEFAULT_CONFIG,
) -> None:
    """Print, per gated metric, the smallest drop the suite would catch 4 times in 5."""
    loaded, packs = load_project(config)
    spec = find_suite(loaded, suite)
    root = config_root(config)
    cases = load_suite_cases(spec, root, "dev").cases
    recorded = read_run(run) if run is not None else None
    gated = sorted(m for m in spec.gate.metrics if m not in LOWER_IS_BETTER)
    if not gated:
        typer.echo(f"suite {suite}: no higher-is-better metric is gated")
        return
    judges = {c.metric: c for c in judge_checks(build_checks(spec, root, packs, ClientPool()))}
    typer.echo(f"suite {suite}: power {DETECT_POWER:.0%}, paired pass-or-fail units")
    for metric in gated:
        rule = _Rule(spec.gate, metric, judges.get(metric))
        for line in _metric_lines(_units(cases), recorded, rule):
            typer.echo(line)


def register(app: typer.Typer) -> None:
    app.command()(init)
    app.command()(validate)
    app.command()(power)
    commands_suite.register(app)

"""The suite-building commands: ``perturb``, ``audit`` and ``judge calibrate``.

The HTTP client, the judge and the target stack are imported inside the commands that
use them, so registering these commands costs the other commands nothing.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Annotated

import typer

from kasauti.audit.mutators import MUTATORS
from kasauti.audit.report import AuditReport, render_audit, render_audit_text
from kasauti.audit.runner import audit as run_audit
from kasauti.commands_base import guarded, warning_line
from kasauti.files import CliError, read_run
from kasauti.judge.labels import load_labels
from kasauti.judge.rubric import load_rubric
from kasauti.loader import load_cases
from kasauti.models import (
    EXIT_FAIL,
    Calibration,
    Case,
    CaseOutput,
    RunResult,
    SuiteConfig,
    check_target_url,
)
from kasauti.perturb.generate import generate, write_cases
from kasauti.protocols import Check, ModelClient, Mutator, Pack, Perturbation
from kasauti.wiring import (
    DEFAULT_BASE_URL,
    DEFAULT_KEY_ENV,
    JUDGE,
    ClientPool,
    build_checks,
    check_key_env,
    config_root,
    find_suite,
    load_project,
    load_suite_cases,
    resolve,
)

if TYPE_CHECKING:
    from kasauti.clients.openai_compat import OpenAICompatClient

ConfigOpt = Annotated[Path, typer.Option("--config", help="Path to kasauti.yaml.")]
SuiteOpt = Annotated[str, typer.Option("--suite", help="Suite name in the config.")]
BaseUrlOpt = Annotated[str, typer.Option("--base-url", help="OpenAI-compatible base URL.")]
KeyEnvOpt = Annotated[str, typer.Option("--api-key-env", help="Variable holding the API key.")]
DEFAULT_CONFIG = Path("kasauti.yaml")

judge_app = typer.Typer(help="Judge tools.", no_args_is_help=True, rich_markup_mode=None)


def make_client(base_url: str, api_key: str) -> OpenAICompatClient:
    """The model client for model-backed commands; tests replace it."""
    from kasauti.clients.openai_compat import OpenAICompatClient  # noqa: PLC0415

    return OpenAICompatClient(base_url, api_key)


def check_model_endpoint(base_url: str, key_env: str) -> None:
    """The judge check's rules for ``--base-url`` and ``--api-key-env``. Raises ``ValueError``."""
    check_key_env(key_env, "--api-key-env")
    try:
        check_target_url(base_url)
    except ValueError as exc:
        raise ValueError(f"--base-url: {exc}") from None


async def _close(client: ModelClient | None) -> None:
    closer = getattr(client, "aclose", None)
    if closer is not None:
        await closer()


# --------------------------------------------------------------------------
# perturb
# --------------------------------------------------------------------------


def _ops(ops: str | None, suite: SuiteConfig) -> list[str]:
    if ops:
        chosen = [op.strip() for op in ops.split(",") if op.strip()]
    else:
        chosen = list(suite.invariance.ops) if suite.invariance is not None else []
    if not chosen:
        raise CliError("no perturbation ops: pass --ops or set invariance.ops in the suite")
    return chosen


def _pack_perturbations(
    packs: Mapping[str, Pack], preferred: str | None, root: Path
) -> dict[str, Perturbation]:
    """Every pack's perturbations, rooted at the project; the suite's own pack wins clashes."""
    found: dict[str, Perturbation] = {}
    for name in sorted(packs, key=lambda n: n == preferred):
        for op_name, op in packs[name].perturbations().items():
            with_root = getattr(op, "with_root", None)
            found[op_name] = with_root(root) if callable(with_root) else op
    return found


def _out_path(out: Path | None, suite: SuiteConfig, root: Path) -> Path:
    if out is not None:
        return out
    if suite.invariance is not None:
        return resolve(root, suite.invariance.cases)
    raise CliError("no output file: pass --out or set invariance.cases in the suite")


def _perturb_client(model: str | None, base_url: str, key_env: str) -> ModelClient | None:
    if model is None:
        return None
    check_model_endpoint(base_url, key_env)
    key = os.environ.get(key_env)
    if not key:
        warning_line(f"{key_env} is not set: model-backed ops read the variant cache only")
        return None
    return make_client(base_url, key)


async def _generate(
    cases: list[Case],
    ops: list[str],
    *,
    seed: int,
    client: ModelClient | None,
    model: str | None,
    cache_path: Path,
    extra: dict[str, Perturbation],
) -> list[Case]:
    try:
        return await generate(
            cases, ops, seed=seed, client=client, model=model, cache_path=cache_path, extra=extra
        )
    finally:
        await _close(client)


@guarded
def perturb(
    *,
    suite: SuiteOpt,
    ops: Annotated[str | None, typer.Option("--ops", help="Comma-separated operators.")] = None,
    out: Annotated[Path | None, typer.Option("--out", help="Derived cases file.")] = None,
    seed: Annotated[int, typer.Option("--seed")] = 0,
    model: Annotated[str | None, typer.Option("--model", help="Model for model ops.")] = None,
    base_url: BaseUrlOpt = DEFAULT_BASE_URL,
    api_key_env: KeyEnvOpt = DEFAULT_KEY_ENV,
    config: ConfigOpt = DEFAULT_CONFIG,
) -> None:
    """Write invariance cases derived from the suite's cases."""
    loaded, packs = load_project(config)
    spec = find_suite(loaded, suite)
    root = config_root(config)
    cases = load_cases(resolve(root, spec.cases), None)
    target = _out_path(out, spec, root)
    chosen, extra = _ops(ops, spec), _pack_perturbations(packs, spec.pack, root)
    # The client is made last, so nothing that can fail runs between it and its close.
    client = _perturb_client(model, base_url, api_key_env)
    import asyncio  # noqa: PLC0415 - asyncio stays off the CLI start-up path

    derived = asyncio.run(
        _generate(
            cases,
            chosen,
            seed=seed,
            client=client,
            model=model,
            cache_path=target.with_suffix(".variants.jsonl"),
            extra=extra,
        )
    )
    write_cases(derived, target)
    typer.echo(f"wrote {len(derived)} derived case(s) from {len(cases)} source(s) to {target}")


# --------------------------------------------------------------------------
# audit
# --------------------------------------------------------------------------


def _mutators(packs: Mapping[str, Pack], pack: str | None) -> dict[str, Mutator]:
    chosen: dict[str, Mutator] = {name: make() for name, make in MUTATORS.items()}
    if pack is not None and pack in packs:
        chosen.update(packs[pack].mutators())
    return chosen


async def _audit(
    cases: list[Case],
    outputs: list[CaseOutput],
    checks: list[Check],
    spec: SuiteConfig,
    *,
    seed: int,
    mutators: dict[str, Mutator],
    pool: ClientPool,
) -> AuditReport:
    try:
        return await run_audit(cases, outputs, checks, gate=spec.gate, seed=seed, mutators=mutators)
    finally:
        await pool.aclose()


def _fresh_run(
    config: Path, suite: str, trials: int | None, cache_dir: Path | None, *, include_judge: bool
) -> RunResult:
    """A run for the audit; judge checks are built (and paid for) only when it uses them."""
    from kasauti.pipeline import run_once  # noqa: PLC0415 - loads the target stack

    return run_once(
        config,
        suite,
        trials=trials,
        cache_dir=None if cache_dir is None else cache_dir.absolute(),
        include_judge=include_judge,
    )


def _unexercised_judge_floors(spec: SuiteConfig, *, include_judge: bool) -> list[str]:
    """A line per gated judge-scored metric the audit leaves out without --include-judge."""
    if include_judge:
        return []
    metrics = sorted(
        {
            c.metric_name
            for c in spec.checks
            if c.check == JUDGE and c.metric_name in spec.gate.metrics
        }
    )
    return [
        f"{metric}: judge-scored and gated, but judge checks were not included "
        "(--include-judge), so its floors were not exercised"
        for metric in metrics
    ]


@guarded
def audit(
    *,
    suite: SuiteOpt,
    run: Annotated[Path | None, typer.Option("--run", help="Recorded run file.")] = None,
    seed: Annotated[int, typer.Option("--seed")] = 0,
    include_judge: Annotated[bool, typer.Option("--include-judge")] = False,
    trials: Annotated[int | None, typer.Option("--trials", min=1, help="Trials per case.")] = None,
    cache_dir: Annotated[
        Path | None, typer.Option("--cache-dir", help="Output cache (default .kasauti/cache).")
    ] = None,
    fmt: Annotated[str, typer.Option("--format", help="text or md.")] = "text",
    config: ConfigOpt = DEFAULT_CONFIG,
) -> None:
    """Test the tests: do-nothing targets and planted faults. Exit 1 when the suite is broken."""
    if fmt not in ("text", "md"):
        raise CliError("--format must be text or md")
    loaded, packs = load_project(config)
    spec = find_suite(loaded, suite)
    root = config_root(config)
    cases = load_suite_cases(spec, root, "dev").cases
    if not cases:
        raise CliError(f"nothing could be audited: suite {suite!r} has no dev cases")
    recorded = (
        read_run(run)
        if run is not None
        else _fresh_run(config, suite, trials, cache_dir, include_judge=include_judge)
    )
    own = {c.id for c in cases}
    outputs = [o for o in recorded.outputs if o.case_id in own]
    if not any(o.error is None for o in outputs):
        raise CliError(
            "nothing could be audited: no recorded output of this suite's dev cases is free "
            "of errors, so no fault could be planted and no floor was exercised"
        )
    for line in _unexercised_judge_floors(spec, include_judge=include_judge):
        typer.echo(line)
    pool = ClientPool()
    checks = build_checks(spec, root, packs, pool, include_judge=include_judge)
    import asyncio  # noqa: PLC0415 - asyncio stays off the CLI start-up path

    report = asyncio.run(
        _audit(
            cases, outputs, checks, spec, seed=seed, mutators=_mutators(packs, spec.pack), pool=pool
        )
    )
    typer.echo(render_audit(report) if fmt == "md" else render_audit_text(report), nl=False)
    if report.broken:
        raise typer.Exit(EXIT_FAIL)


# --------------------------------------------------------------------------
# judge calibrate
# --------------------------------------------------------------------------


async def _calibrate(
    rubric: Path, labels: Path, client: ModelClient, model: str, threshold: float
) -> Calibration:
    from kasauti.judge.calibration import calibrate  # noqa: PLC0415 - loads the judge stack

    try:
        return await calibrate(
            load_rubric(rubric), load_labels(labels), client, model, threshold=threshold
        )
    finally:
        await _close(client)


@judge_app.command("calibrate")
@guarded
def judge_calibrate(
    *,
    rubric: Annotated[Path, typer.Option("--rubric", help="Rubric YAML.")],
    labels: Annotated[Path, typer.Option("--labels", help="Human labels, CSV or JSONL.")],
    model: Annotated[str, typer.Option("--model", help="Judge model id.")],
    out: Annotated[Path, typer.Option("--out", help="Calibration JSON to write.")],
    threshold: Annotated[float, typer.Option("--threshold")] = 1.0,
    base_url: BaseUrlOpt = DEFAULT_BASE_URL,
    api_key_env: KeyEnvOpt = DEFAULT_KEY_ENV,
    config: ConfigOpt = DEFAULT_CONFIG,  # frozen flag: calibration reads no suite
) -> None:
    """Measure the judge against human labels and write the calibration."""
    from kasauti.judge.calibration import describe, save_calibration  # noqa: PLC0415
    from kasauti.judge.check import parse_threshold  # noqa: PLC0415

    level = parse_threshold(threshold)
    check_model_endpoint(base_url, api_key_env)
    key = os.environ.get(api_key_env)
    if not key:
        raise CliError(f"environment variable {api_key_env} is not set")
    client = make_client(base_url, key)
    import asyncio  # noqa: PLC0415 - asyncio stays off the CLI start-up path

    cal = asyncio.run(_calibrate(rubric, labels, client, model, level))
    save_calibration(cal, out)
    typer.echo(describe(cal))
    typer.echo(f"wrote {out}")


def register(app: typer.Typer) -> None:
    app.command()(perturb)
    app.command()(audit)
    app.add_typer(judge_app, name="judge")

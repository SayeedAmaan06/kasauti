"""The ``kasauti`` command line (AGENTS.md "The command line": frozen, the Action uses it).

Exit codes: 0 pass or warn, 1 fail, 2 error or bad config. Errors are one line
per problem on stderr. No command prints a case input or a model output unless
``--show-inputs`` asks for it.

Start-up cost: the target stack (httpx, asyncio subprocesses) and the judge stack
(jsonschema, the model client) are imported only by the commands that call a target
or a judge, so ``--help``, ``gate``, ``report``, ``compare`` and ``validate`` on a
suite with no judge never load them. ``tests/cli/test_cold_start.py`` guards this.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING, Annotated

import typer

from kasauti import aggregate, commands_comment, commands_tools
from kasauti.commands_base import guarded, setup_logging, utf8_streams, warning_line
from kasauti.commands_comment import workflow_annotation
from kasauti.commands_report import case_details, compare_runs, render_reports
from kasauti.files import CliError, ComparisonFile, read_comparison, read_run, write_model
from kasauti.models import EXIT_ERROR, EXIT_OK, RunResult, Split
from kasauti.report.text import render_text
from kasauti.wiring import find_suite, load_project

if TYPE_CHECKING:
    from kasauti.ci import CiOptions, CiOutcome

app = typer.Typer(
    name="kasauti",
    help="An eval harness with a statistically honest CI gate.",
    add_completion=False,
    no_args_is_help=True,
    pretty_exceptions_enable=False,
    rich_markup_mode=None,
)

ConfigOpt = Annotated[Path, typer.Option("--config", help="Path to kasauti.yaml.")]
SuiteOpt = Annotated[str, typer.Option("--suite", help="Suite name in the config.")]
TrialsOpt = Annotated[int | None, typer.Option("--trials", min=1, help="Trials per case.")]
CacheOpt = Annotated[
    Path | None, typer.Option("--cache-dir", help="Output cache (default .kasauti/cache).")
]
DEFAULT_CONFIG = Path("kasauti.yaml")
# `kasauti run --split holdout` on a suite with no holdout cases. The holdout job in
# gate.yml matches this text and reports it as information, not a failure.
NO_HOLDOUT_CASES = "no cases ran: this suite has no holdout cases"


@app.callback()
def main(
    ctx: typer.Context,
    verbose: Annotated[bool, typer.Option("-v", "--verbose", help="Debug logging.")] = False,
) -> None:
    """An eval harness with a statistically honest CI gate."""
    utf8_streams()
    # Closing the context runs on every exit path: return, typer.Exit, any exception.
    ctx.call_on_close(setup_logging(verbose))


def _cache_dir(value: Path | None) -> Path | None:
    return None if value is None else value.absolute()


def run_ci_job(config: Path, suite: str, base_dir: Path, options: CiOptions) -> CiOutcome:
    """``kasauti.ci.run_ci_job``, imported on first use: it loads the target stack."""
    from kasauti.ci import run_ci_job as job  # noqa: PLC0415 - see the module docstring

    return job(config, suite, base_dir, options)


@app.command()
@guarded
def run(
    *,
    suite: SuiteOpt,
    out: Annotated[Path, typer.Option("--out", help="Run file to write.")],
    split: Annotated[str, typer.Option("--split", help="dev or holdout.")] = "dev",
    replay: Annotated[bool, typer.Option("--replay", help="Cache only, no target calls.")] = False,
    trials: TrialsOpt = None,
    cache_dir: CacheOpt = None,
    config: ConfigOpt = DEFAULT_CONFIG,
) -> None:
    """Run one suite and write a run file. Exit 2 when no case ran or too many errored."""
    if split not in ("dev", "holdout"):
        raise CliError("--split must be dev or holdout")
    chosen: Split = "dev" if split == "dev" else "holdout"
    from kasauti.pipeline import run_once  # noqa: PLC0415 - see the module docstring

    result = run_once(
        config, suite, split=chosen, replay=replay, trials=trials, cache_dir=_cache_dir(cache_dir)
    )
    if not result.outputs:
        # Nothing ran, so nothing was checked: never a green run.
        raise CliError(
            NO_HOLDOUT_CASES
            if chosen == "holdout"
            else f"no cases ran: suite {suite!r} has no {chosen} cases"
        )
    write_model(out, result)
    errored = sum(o.error is not None for o in result.outputs)
    typer.echo(
        f"suite {suite}: {len(result.outputs)} output(s), {errored} errored, "
        f"{sum(o.cached for o in result.outputs)} from cache; wrote {out}"
    )
    loaded, _ = load_project(config)
    problem = run_error_problem(result, find_suite(loaded, suite).gate.max_error_rate)
    if problem is not None:
        raise CliError(problem)


def run_error_problem(result: RunResult, limit: float) -> str | None:
    """Why a run cannot be trusted (its error rate, as the gate counts it), or None."""
    if not result.outputs:
        return None
    rate = aggregate.error_rate(result)
    if rate <= limit:
        return None
    return (
        f"error rate {rate:.1%} is above max_error_rate {limit:.1%}; "
        "the run file was written, but this run cannot be trusted"
    )


@app.command()
@guarded
def compare(
    *,
    base: Annotated[Path, typer.Option("--base", help="Base run file.")],
    head: Annotated[Path, typer.Option("--head", help="Head run file.")],
    out: Annotated[Path, typer.Option("--out", help="cmp.json to write.")],
    suite: Annotated[str | None, typer.Option("--suite", help="Suite for the gate.")] = None,
    config: ConfigOpt = DEFAULT_CONFIG,
) -> None:
    """Compare two run files and write cmp.json."""
    base_run, head_run = read_run(base), read_run(head)
    name = suite or head_run.manifest.suite
    loaded, _ = load_project(config)
    file = compare_runs(base_run, head_run, find_suite(loaded, name).gate)
    write_model(out, file)
    typer.echo(f"compared {len(file.comparison.deltas)} metric(s); wrote {out}")


def _matching(path: Path, suite: str | None) -> ComparisonFile:
    file = read_comparison(path)
    if suite is not None and suite != file.suite:
        raise CliError(f"{path} compares suite {file.suite!r}, not {suite!r}")
    return file


@app.command()
@guarded
def gate(
    *,
    comparison: Annotated[Path, typer.Option("--comparison", help="cmp.json to gate.")],
    suite: Annotated[str | None, typer.Option("--suite", help="Expected suite.")] = None,
    config: ConfigOpt = DEFAULT_CONFIG,  # frozen flag: the file holds the gate
) -> None:
    """Apply the gate to cmp.json. Exit 0 pass or warn, 1 fail, 2 error."""
    file = _matching(comparison, suite)
    verdict, _, _ = render_reports(file)
    typer.echo(render_text(file.comparison, verdict), nl=False)
    raise typer.Exit(verdict.exit_code)


@app.command()
@guarded
def report(
    *,
    comparison: Annotated[Path, typer.Option("--comparison", help="cmp.json to render.")],
    fmt: Annotated[str, typer.Option("--format", help="md or json.")] = "md",
    base: Annotated[Path | None, typer.Option("--base", help="Accepted; not needed.")] = None,
    head: Annotated[Path | None, typer.Option("--head", help="Head run file.")] = None,
    show_inputs: Annotated[bool, typer.Option("--show-inputs")] = False,
    config: ConfigOpt = DEFAULT_CONFIG,  # frozen flag: the file is enough
) -> None:
    """Print the report for cmp.json as markdown or JSON."""
    if fmt not in ("md", "json"):
        raise CliError("--format must be md or json")
    file = _matching(comparison, None)  # --base is accepted but unused: cmp.json holds base
    details = case_details(read_run(head), None) if head is not None and show_inputs else None
    _, md, js = render_reports(file, show_inputs=show_inputs, details=details)
    typer.echo(md if fmt == "md" else js, nl=False)


@app.command()
@guarded
def ci(
    *,
    suite: SuiteOpt,
    base_dir: Annotated[Path, typer.Option("--base-dir", help="The base checkout.")],
    replay: Annotated[bool, typer.Option("--replay", help="Cache only, no target calls.")] = False,
    trials: TrialsOpt = None,
    out_dir: Annotated[Path, typer.Option("--out-dir")] = Path(".kasauti") / "out",
    comment: Annotated[bool, typer.Option("--comment/--no-comment")] = False,
    pr: Annotated[int | None, typer.Option("--pr", min=1, help="Pull request number.")] = None,
    show_inputs: Annotated[bool, typer.Option("--show-inputs")] = False,
    cache_dir: CacheOpt = None,
    comment_author: Annotated[
        str | None, typer.Option("--comment-author", help="Login the token posts as.")
    ] = None,
    config: ConfigOpt = DEFAULT_CONFIG,
) -> None:
    """Run base and head, gate the change, write reports and the sticky comment."""
    from kasauti.ci import CiOptions  # noqa: PLC0415 - see the module docstring

    options = CiOptions(
        replay=replay,
        trials=trials,
        out_dir=out_dir,
        comment=comment,
        pr=pr,
        show_inputs=show_inputs,
        cache_dir=_cache_dir(cache_dir),
        comment_author=comment_author,
    )
    outcome = run_ci_job(config, suite, base_dir, options)
    typer.echo(outcome.text, nl=False)
    annotation = workflow_annotation(outcome.verdict)
    if annotation is not None and os.environ.get("GITHUB_ACTIONS") == "true":
        typer.echo(annotation)
    for warning in outcome.warnings:
        warning_line(warning)
    raise typer.Exit(outcome.verdict.exit_code)


commands_tools.register(app)
commands_comment.register(app)

__all__ = ["EXIT_ERROR", "EXIT_OK", "app"]

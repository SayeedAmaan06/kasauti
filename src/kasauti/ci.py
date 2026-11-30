"""``kasauti ci``: base and head on the same day, compared, gated and reported.

The head side runs in this process; the base side runs as a child
``python -m kasauti run`` in the base checkout, sharing the head's cache directory,
so base and head never share imported target code. ``GITHUB_TOKEN`` is held back
from both runs and used only for the sticky comment, whose failure is a warning
and never changes the verdict.
"""

from __future__ import annotations

import asyncio
import logging
import os
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path

import httpx

from kasauti.commands_report import case_details, compare_runs, render_reports
from kasauti.config import ConfigError
from kasauti.files import CliError, ComparisonFile, read_run, write_model, write_text
from kasauti.github import GitHubError, upsert_comment, write_step_summary
from kasauti.loader import CaseFileError
from kasauti.manifest import behaviour_key, build_manifest, git_sha, suite_fingerprint
from kasauti.models import (
    Case,
    Comparison,
    GateSpec,
    RunResult,
    SuiteConfig,
    Verdict,
)
from kasauti.pipeline import open_cache, run_once
from kasauti.report.markdown import marker_for
from kasauti.report.text import render_text
from kasauti.wiring import config_root, find_suite, load_project, load_suite_cases

logger = logging.getLogger("kasauti.ci")

NO_CHANGE = "no behaviour files changed"
TOKEN_ENV = "GITHUB_TOKEN"  # noqa: S105 - a variable name, not a secret
REPO_ENV = "GITHUB_REPOSITORY"
CHILD_ERROR = "kasauti: error:"
MAX_RELAYED_CHARS = 200
# The base run gets at most this long; a hung base target must not block CI forever.
BASE_RUN_TIMEOUT_S = 6 * 3600.0
# Variables no run needs: the runner's own credentials (ID token requests, cache, results).
_HELD_BACK_PREFIXES = ("ACTIONS_",)


@dataclass(frozen=True)
class CiOptions:
    replay: bool = False
    trials: int | None = None
    out_dir: Path = Path(".kasauti") / "out"
    comment: bool = False
    pr: int | None = None
    show_inputs: bool = False
    cache_dir: Path | None = None
    comment_author: str | None = None


@dataclass
class CiOutcome:
    verdict: Verdict
    text: str
    warnings: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class _Side:
    suite: SuiteConfig | None
    root: Path
    cases: list[Case]
    reason: str = ""


def _relative_config(config_path: Path) -> Path:
    """``--config`` relative to the working directory, refusing one that climbs out of it."""
    try:
        resolved = (Path.cwd() / config_path).resolve()
        return resolved.relative_to(Path.cwd().resolve())
    except ValueError:
        raise CliError(
            "--config must lie inside the working directory, so the base checkout can be "
            "read at the same relative path"
        ) from None


def _load_side(config_path: Path, suite_name: str, *, required: bool) -> _Side:
    root = config_root(config_path)
    try:
        if not required and not config_path.is_file():
            return _Side(None, root, [], f"the base checkout has no {config_path.name}")
        config, _ = load_project(config_path)
        suite = find_suite(config, suite_name)
        cases = load_suite_cases(suite, root, "dev").all
    except (ConfigError, CaseFileError, ValueError) as exc:
        if required:
            raise
        first = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
        return _Side(None, root, [], f"the base suite could not be loaded ({first})")
    return _Side(suite, root, cases)


def _held_back(name: str) -> bool:
    upper = name.upper()
    return upper == TOKEN_ENV or upper.startswith(_HELD_BACK_PREFIXES)


@contextmanager
def _token_held_back() -> Iterator[str | None]:
    """Hide ``GITHUB_TOKEN`` and ``ACTIONS_*`` from both runs; restore them after.

    Head's ``python`` targets and ``custom`` checks run in this process, so the
    variables leave ``os.environ`` itself. Yields the token for the comment.
    """
    saved = {k: v for k, v in os.environ.items() if _held_back(k)}
    for name in saved:
        os.environ.pop(name, None)
    try:
        yield saved.get(TOKEN_ENV)
    finally:
        os.environ.update(saved)


def _child_env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if not _held_back(k)}


def _relayed(stderr: str) -> str | None:
    """The child's last own error line, without control characters and capped."""
    said = [line for line in stderr.splitlines() if line.startswith(CHILD_ERROR)]
    if not said:
        return None
    text = "".join(ch for ch in said[-1].removeprefix(CHILD_ERROR) if ch.isprintable()).strip()
    return text[:MAX_RELAYED_CHARS]


def _run_base(
    config_path: Path, suite: str, base_dir: Path, *, out: Path, cache_dir: Path, opts: CiOptions
) -> RunResult:
    argv = [sys.executable, "-m", "kasauti", "run", "--config", str(config_path)]
    argv += ["--suite", suite, "--split", "dev", "--out", str(out), "--cache-dir", str(cache_dir)]
    if opts.replay:
        argv.append("--replay")
    if opts.trials is not None:
        argv += ["--trials", str(opts.trials)]
    out.unlink(missing_ok=True)
    try:
        done = subprocess.run(  # noqa: S603 - our own interpreter and module, fixed argv
            argv,
            cwd=base_dir,
            env=_child_env(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=BASE_RUN_TIMEOUT_S,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise CliError(f"the base run took longer than {BASE_RUN_TIMEOUT_S:g}s") from None
    except OSError as exc:
        raise CliError(f"could not start the base run: {type(exc).__name__}") from None
    # A run file means the run finished; an exit code of 2 with a file is a high error
    # rate, which the gate's error rule turns into `error` from the file itself.
    if out.is_file():
        return read_run(out)
    # Only the child's own error lines: anything else could be target output.
    detail = _relayed(done.stderr) or f"exit code {done.returncode}"
    raise CliError(f"the base run failed: {detail}")


def _empty_run(head: RunResult, base_root: Path) -> RunResult:
    manifest = head.manifest.model_copy(update={"git_sha": git_sha(base_root)})
    return RunResult(manifest=manifest, outputs=[], scores=[])


def _shortcut_file(
    head: _Side, base: _Side, suite: SuiteConfig, trials: int | None
) -> tuple[ComparisonFile, RunResult, RunResult]:
    fingerprint = suite_fingerprint(suite, head.root)
    count = trials if trials is not None else suite.trials

    def run_of(side: _Side) -> RunResult:
        manifest = build_manifest(
            suite,
            "dev",
            side.cases,
            [],
            target_fingerprint=fingerprint,
            trials=count,
            root=side.root,
        )
        return RunResult(manifest=manifest, outputs=[], scores=[])

    base_run, head_run = run_of(base), run_of(head)
    file = ComparisonFile(
        suite=suite.name,
        comparison=Comparison(deltas=[], notes=[f"{NO_CHANGE}: no target was called"]),
        gate=suite.gate,
        manifests={"base": base_run.manifest, "head": head_run.manifest},
        shortcut=NO_CHANGE,
    )
    return file, base_run, head_run


def _no_change(head: _Side, base: _Side) -> bool:
    if head.suite is None or base.suite is None:
        return False
    head_key = behaviour_key(head.suite, head.root, head.cases)
    return head_key is not None and head_key == behaviour_key(base.suite, base.root, base.cases)


def _gate_runs(
    config_path: Path, suite_name: str, base_dir: Path, rel: Path, opts: CiOptions
) -> tuple[ComparisonFile, RunResult, RunResult, list[Case]]:
    head = _load_side(config_path, suite_name, required=True)
    if head.suite is None:  # required=True raises instead; this keeps the type narrow
        raise CliError(f"no suite named {suite_name!r}")
    base = _load_side(base_dir / rel, suite_name, required=False)
    cache = open_cache(head.root, opts.cache_dir)
    if _no_change(head, base):
        file, base_run, head_run = _shortcut_file(head, base, head.suite, opts.trials)
        return file, base_run, head_run, head.cases
    head_run = run_once(
        config_path,
        suite_name,
        split="dev",
        replay=opts.replay,
        trials=opts.trials,
        cache_dir=cache.dir,
    )
    if base.suite is None:
        reason = f"comparison skipped, head only: {base.reason}; floors and safety still apply"
        base_run = _empty_run(head_run, base.root)
        file = compare_runs(
            base_run,
            head_run,
            head.suite.gate,
            extra_reasons=[reason],
            notes=[reason],
            head_only=True,
        )
        return file, base_run, head_run, head.cases
    base_run = _run_base(
        base_dir / rel,
        suite_name,
        base_dir,
        out=opts.out_dir / "base.json",
        cache_dir=cache.dir,
        opts=opts,
    )
    gate, notes = _gate_for(head.suite, base.suite, opts)
    file = compare_runs(base_run, head_run, gate, notes=notes)
    return file, base_run, head_run, head.cases


def _gate_for(head: SuiteConfig, base: SuiteConfig, opts: CiOptions) -> tuple[GateSpec, list[str]]:
    """Head's gate, except on a replay run (a fork: no secrets), where base's gate holds.

    A fork can edit ``kasauti.yaml``; replaying cached outputs under a gate it loosened
    would be a false pass, so an untrusted run is judged by the rules already merged.
    """
    if not opts.replay or head.gate == base.gate:
        return head.gate, []
    return base.gate, ["replay run: the gate rules come from base, not from this change"]


async def _post(
    repo: str, pr: int, body: str, *, marker: str, token: str, author: str | None
) -> None:
    async with httpx.AsyncClient(trust_env=False, timeout=30.0) as http:
        if author:
            await upsert_comment(repo, pr, body, marker, token, http, author=author)
        else:
            await upsert_comment(repo, pr, body, marker, token, http)


def _comment(md: str, suite: str, token: str | None, opts: CiOptions) -> list[str]:
    repo = os.environ.get(REPO_ENV, "")
    if not repo or not token or opts.pr is None:
        given = ((REPO_ENV, repo), (TOKEN_ENV, token), ("--pr", opts.pr))
        missing = [name for name, value in given if not value]
        return [f"comment not posted: {', '.join(missing)} not set"]
    marker = marker_for(suite)
    try:
        asyncio.run(
            _post(repo, opts.pr, md, marker=marker, token=token, author=opts.comment_author)
        )
    except (GitHubError, httpx.HTTPError, ValueError, OSError) as exc:
        logger.debug("comment failed: %s", type(exc).__name__)
        return [
            f"comment not posted: {exc if isinstance(exc, GitHubError) else type(exc).__name__}"
        ]
    return []


def _summary(md: str) -> list[str]:
    try:
        write_step_summary(md)
    except OSError as exc:
        return [f"job summary not written: {type(exc).__name__}"]
    return []


def run_ci_job(config_path: Path, suite_name: str, base_dir: Path, opts: CiOptions) -> CiOutcome:
    """Run ``kasauti ci``. Raises ``CliError`` (exit 2) when the job cannot run at all."""
    rel = _relative_config(config_path)
    if not base_dir.is_dir():
        raise CliError(f"--base-dir {base_dir} is not a directory")
    base_dir = base_dir.absolute()
    opts = replace(opts, out_dir=opts.out_dir.absolute())
    with _token_held_back() as token:
        file, base_run, head_run, cases = _gate_runs(config_path, suite_name, base_dir, rel, opts)
    out = opts.out_dir
    details = case_details(head_run, cases) if opts.show_inputs else None
    verdict, md, js = render_reports(file, show_inputs=opts.show_inputs, details=details)
    write_model(out / "base.json", base_run)
    write_model(out / "head.json", head_run)
    write_model(out / "cmp.json", file)
    write_text(out / "report.md", md)
    write_text(out / "report.json", js)
    warnings = _summary(md)
    if opts.comment:
        warnings += _comment(md, file.suite, token, opts)
    return CiOutcome(verdict=verdict, text=render_text(file.comparison, verdict), warnings=warnings)

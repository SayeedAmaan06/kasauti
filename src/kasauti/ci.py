"""``kasauti ci``: base and head on the same day, compared, gated and reported.

The head side runs in this process; the base side runs as a child
``python -P -m kasauti run`` in the base checkout, sharing the head's cache directory,
so base and head never share imported target code. The runner's credentials and
command files (``GITHUB_TOKEN``, ``ACTIONS_*``, ``GITHUB_ENV`` and the like) are held
back from both runs; the token is used only for an optional sticky comment, whose
failure is a warning and never changes the verdict. A replay run (a fork, no
secrets) takes every rule from the base config: see :func:`kasauti.pipeline.plan_run`.
"""

from __future__ import annotations

import asyncio
import os
import sys
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import IO, Any

from kasauti.cache import Cache
from kasauti.commands_comment import post_comment, write_verdict_output
from kasauti.commands_report import case_details, compare_runs, render_reports, shortcut_file
from kasauti.config import ConfigError
from kasauti.files import (
    CliError,
    ComparisonFile,
    read_run,
    refuse_symlinked_dir,
    write_model,
    write_text,
)
from kasauti.github import write_step_summary
from kasauti.loader import CaseFileError
from kasauti.manifest import behaviour_key, build_manifest, git_sha, suite_fingerprint
from kasauti.models import Case, RunResult, SuiteConfig, Verdict
from kasauti.pipeline import RunOptions, open_cache, plan_run, run_plan
from kasauti.report.text import render_text
from kasauti.targets.child import CREATE_NEW_PROCESS_GROUP, Child
from kasauti.targets.proc import kill_tree
from kasauti.wiring import config_root, find_suite, load_project, load_suite_cases

NO_CHANGE = "no behaviour files changed"
TOKEN_ENV = "GITHUB_TOKEN"  # noqa: S105 - a variable name, not a secret
CHILD_ERROR = "kasauti: error:"
MAX_RELAYED_CHARS = 200
MAX_BASE_REASON_CHARS = 40
# The base run gets at most this long; a hung base target must not block CI forever.
BASE_RUN_TIMEOUT_S = 6 * 3600.0
# Held back from target code and the base child: the runner's credentials, and the
# files through which a step changes later steps (environment, PATH, outputs, state).
# The job summary is written by Kasauti itself, after the variables are restored.
HELD_BACK_NAMES = frozenset(
    {TOKEN_ENV, "GITHUB_ENV", "GITHUB_PATH", "GITHUB_OUTPUT", "GITHUB_STATE", "GITHUB_STEP_SUMMARY"}
)
_HELD_BACK_PREFIXES = ("ACTIONS_",)
REPLAY_NOTE = (
    "replay run: the cases, checks, trials and gate rules come from base, not from this change"
)
OUTPUT_ENV = "GITHUB_OUTPUT"
# Only the tail of the base child's stderr is kept: its own error line comes last.
MAX_CHILD_STDERR_BYTES = 64 * 1024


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
        # Short enough that the whole head-only reason fits the report's reason width.
        first = first[:MAX_BASE_REASON_CHARS]
        return _Side(None, root, [], f"the base suite could not be loaded ({first})")
    return _Side(suite, root, cases)


def _held_back(name: str) -> bool:
    upper = name.upper()
    return upper in HELD_BACK_NAMES or upper.startswith(_HELD_BACK_PREFIXES)


@contextmanager
def _token_held_back() -> Iterator[str | None]:
    """Hide the runner's credentials and command files from both runs; restore them after.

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


def _tail(handle: IO[bytes]) -> str:
    """The last ``MAX_CHILD_STDERR_BYTES`` of what the child wrote, decoded with replacement."""
    size = handle.seek(0, os.SEEK_END)
    handle.seek(max(0, size - MAX_CHILD_STDERR_BYTES))
    return handle.read(MAX_CHILD_STDERR_BYTES).decode("utf-8", "replace")


def _group_flags() -> dict[str, Any]:
    """Start the child in its own process group, so ``kill_tree`` reaches its children."""
    if sys.platform == "win32":
        return {"creationflags": CREATE_NEW_PROCESS_GROUP}
    return {"start_new_session": True}


async def _run_child_async(
    argv: list[str], cwd: Path, env: dict[str, str], timeout_s: float, err: IO[bytes]
) -> int | None:
    proc = await asyncio.create_subprocess_exec(
        *argv,
        cwd=str(cwd),
        env=env,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=err,
        **_group_flags(),
    )
    try:
        return await asyncio.wait_for(proc.wait(), timeout_s)
    except TimeoutError:
        await _kill_child_tree(proc)
        return None
    except BaseException:
        # Interrupted or cancelled: never leave the base run and its targets behind.
        if proc.returncode is None:
            await _kill_child_tree(proc)
        raise


async def _kill_child_tree(proc: asyncio.subprocess.Process) -> None:
    child = Child(
        pid=proc.pid,
        stdout=asyncio.StreamReader(),
        feed=_no_feed,
        wait=proc.wait,
        poll=lambda: proc.returncode,
        kill=proc.kill,
        close=lambda: None,
    )
    await kill_tree(child)


async def _no_feed(_data: bytes) -> None:
    return None


def _run_child(
    argv: list[str], cwd: Path, env: dict[str, str], timeout_s: float
) -> tuple[int | None, str]:
    """Run ``argv`` with no stdin; ``(exit code, stderr tail)``, or ``(None, "")`` on timeout.

    On timeout the whole process tree is killed. Stderr goes to a temporary file and
    only its tail is read back, so a chatty child costs bounded memory.
    """
    with tempfile.TemporaryFile() as err:
        code = asyncio.run(_run_child_async(argv, cwd, env, timeout_s, err))
        return (None, "") if code is None else (code, _tail(err))


def _base_argv(
    config_path: Path, suite: str, out: Path, cache_dir: Path, opts: CiOptions
) -> list[str]:
    # -P: the base checkout's own directory never shadows the installed kasauti.
    argv = [sys.executable, "-P", "-m", "kasauti", "run", "--config", str(config_path)]
    argv += ["--suite", suite, "--split", "dev", "--out", str(out), "--cache-dir", str(cache_dir)]
    if opts.replay:
        argv.append("--replay")
    if opts.trials is not None:
        argv += ["--trials", str(opts.trials)]
    return argv


def _run_base(
    config_path: Path, suite: str, base_dir: Path, *, out: Path, cache_dir: Path, opts: CiOptions
) -> RunResult:
    argv = _base_argv(config_path, suite, out, cache_dir, opts)
    out.unlink(missing_ok=True)
    try:
        code, stderr = _run_child(argv, base_dir, _child_env(), BASE_RUN_TIMEOUT_S)
    except OSError as exc:
        raise CliError(f"could not start the base run: {type(exc).__name__}") from None
    if code is None:
        raise CliError(f"the base run took longer than {BASE_RUN_TIMEOUT_S:g}s")
    # A run file means the run finished; an exit code of 2 with a file is a high error
    # rate, which the gate's error rule turns into `error` from the file itself.
    if out.is_file():
        return read_run(out)
    # Only the child's own error lines: anything else could be target output.
    detail = _relayed(stderr) or f"exit code {code}"
    raise CliError(f"the base run failed: {detail}")


def _shortcut_file(
    head: _Side, base: _Side, suite: SuiteConfig, trials: int | None
) -> tuple[ComparisonFile, RunResult, RunResult]:
    fingerprint = suite_fingerprint(suite, head.root)
    count = trials if trials is not None else suite.trials
    base_run, head_run = (
        RunResult(
            manifest=build_manifest(
                suite, "dev", s.cases, [], target_fingerprint=fingerprint, trials=count, root=s.root
            ),
            outputs=[],
            scores=[],
        )
        for s in (base, head)
    )
    return shortcut_file(suite, base_run, head_run, NO_CHANGE), base_run, head_run


def _no_change(head: _Side, base: _Side) -> bool:
    if head.suite is None or base.suite is None:
        return False
    head_key = behaviour_key(head.suite, head.root, head.cases)
    return head_key is not None and head_key == behaviour_key(base.suite, base.root, base.cases)


@dataclass(frozen=True)
class _Job:
    config_path: Path
    suite_name: str
    base_dir: Path
    rel: Path
    opts: CiOptions

    @property
    def base_config(self) -> Path:
        return self.base_dir / self.rel


# The comparison file, the base run (None on the head-only path), the head run, the cases.
_Runs = tuple[ComparisonFile, RunResult | None, RunResult, list[Case]]


def _head_only(job: _Job, head: _Side, suite: SuiteConfig, base: _Side, cache: Cache) -> _Runs:
    if job.opts.replay:
        # Head's own rules are the fork's to write: with no base rules there is no verdict.
        raise CliError(
            f"replay run: {base.reason}, so there are no base rules to judge this change by"
        )
    head_run = run_plan(plan_run(job.config_path, job.suite_name), _run_options(job, cache))
    reason = f"comparison skipped, head only: {base.reason}; floors and safety still apply"
    # No base run exists: the file's base manifest is head's, stamped with base's commit.
    base_manifest = head_run.manifest.model_copy(update={"git_sha": git_sha(base.root)})
    file = compare_runs(
        None,
        head_run,
        suite.gate,
        extra_reasons=[reason],
        notes=[reason],
        base_manifest=base_manifest,
    )
    return file, None, head_run, head.cases


def _run_options(job: _Job, cache: Cache) -> RunOptions:
    return RunOptions(split="dev", replay=job.opts.replay, trials=job.opts.trials, cache=cache)


def _both_sides(job: _Job, head: _Side, base: _Side, cache: Cache) -> _Runs:
    """Head here, base in a child. On replay, head is judged by base's rules throughout."""
    replay = job.opts.replay
    plan = plan_run(job.config_path, job.suite_name, job.base_config if replay else None)
    head_run = run_plan(plan, _run_options(job, cache))
    base_run = _run_base(
        job.base_config,
        job.suite_name,
        job.base_dir,
        out=job.opts.out_dir / "base.json",
        cache_dir=cache.dir,
        opts=job.opts,
    )
    file = compare_runs(base_run, head_run, plan.suite.gate, notes=[REPLAY_NOTE] if replay else [])
    return file, base_run, head_run, base.cases if replay else head.cases


def _gate_runs(job: _Job) -> _Runs:
    head = _load_side(job.config_path, job.suite_name, required=True)
    if head.suite is None:  # required=True raises instead; this keeps the type narrow
        raise CliError(f"no suite named {job.suite_name!r}")
    base = _load_side(job.base_config, job.suite_name, required=False)
    cache = open_cache(head.root, job.opts.cache_dir)
    if _no_change(head, base):
        file, base_run, head_run = _shortcut_file(head, base, head.suite, job.opts.trials)
        return file, base_run, head_run, head.cases
    if base.suite is None:
        return _head_only(job, head, head.suite, base, cache)
    return _both_sides(job, head, base, cache)


def _comment(md: str, suite: str, token: str | None, opts: CiOptions) -> list[str]:
    return post_comment(md, suite, pr=opts.pr, token=token, author=opts.comment_author)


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
    refuse_symlinked_dir(opts.out_dir)
    # Read before the variables are held back; written only by Kasauti, after the run.
    output_file = os.environ.get(OUTPUT_ENV)
    absolute = replace(opts, out_dir=opts.out_dir.absolute())
    job = _Job(config_path, suite_name, base_dir.absolute(), rel, absolute)
    with _token_held_back() as token:
        file, base_run, head_run, cases = _gate_runs(job)
    out = job.opts.out_dir
    details = case_details(head_run, cases) if opts.show_inputs else None
    verdict, md, js = render_reports(file, show_inputs=opts.show_inputs, details=details)
    if base_run is not None:
        write_model(out / "base.json", base_run)
    else:
        (out / "base.json").unlink(missing_ok=True)  # an earlier job's, not this one's
    write_model(out / "head.json", head_run)
    write_model(out / "cmp.json", file)
    write_text(out / "report.md", md)
    write_text(out / "report.json", js)
    warnings = _summary(md) + write_verdict_output(output_file, verdict.status)
    if opts.comment:
        warnings += _comment(md, file.suite, token, opts)
    return CiOutcome(verdict=verdict, text=render_text(file.comparison, verdict), warnings=warnings)

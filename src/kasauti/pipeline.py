"""The run pipeline: config to cases, checks, target, cache, scores and a run file.

``run_once`` makes one run of one suite. ``run_ci`` runs base and head, compares
them, applies the gate and writes every report (``kasauti ci``); the base side runs
in a child process so base and head never share imported target code.

A run may take its rules from another config (``rules_config``): ``kasauti ci
--replay`` judges a fork's head by the base config's cases, checks, rubrics,
calibrations, invariance block, trials and gate, and takes from the head only the
target spec and the files its fingerprint hashes, which key the cached outputs.
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from kasauti.cache import Cache, CacheDirError, CacheTrackingError
from kasauti.checks.scoring import score_outputs
from kasauti.files import CliError
from kasauti.manifest import build_manifest, cache_fingerprint, suite_fingerprint
from kasauti.models import Case, CaseOutput, CaseScore, RunResult, Split, SuiteConfig, Verdict
from kasauti.perturb.invariance import merge_invariance, score_invariance
from kasauti.protocols import Check, Pack, Target
from kasauti.runner import CACHE_MISS, run_suite
from kasauti.targets.factory import open_target
from kasauti.targets.which import resolve_executable
from kasauti.wiring import (
    ClientPool,
    SuiteCases,
    build_checks,
    config_root,
    find_suite,
    judge_preflight_problems,
    load_project,
    load_suite_cases,
    missing_judge_keys,
    require_matching_globs,
    unchecked_safety,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Iterator

    from kasauti.ci import CiOptions

logger = logging.getLogger("kasauti.pipeline")

GITHUB_ACTIONS_ENV = "GITHUB_ACTIONS"


def open_cache(root: Path, cache_dir: Path | None) -> Cache:
    """The output cache; refuses, under GitHub Actions, one holding git-tracked files."""
    try:
        cache = Cache(root, directory=cache_dir)
    except CacheDirError as exc:
        raise CliError(str(exc)) from None
    if os.environ.get(GITHUB_ACTIONS_ENV) == "true":
        # Resolved from PATH only: on Windows a plain lookup would run a checkout's git.bat.
        if resolve_executable("git", Path.cwd(), os.environ) is None:
            # Without git the tracked-file check would answer "nothing tracked": fail closed.
            raise CliError("git is not installed, so the cache cannot be checked for tracked files")
        try:
            tracked = cache.tracked_files()
        except CacheTrackingError as exc:
            raise CliError(f"cannot tell which cache files git tracks: {exc}") from None
        if tracked:
            raise CliError(
                f"the cache directory holds {len(tracked)} git-tracked file(s); a committed "
                "cache could plant outputs, so it is refused in CI"
            )
    return cache


def clusters_of(cases: list[Case]) -> dict[str, str]:
    return {c.id: c.cluster for c in cases if c.cluster is not None}


@dataclass(frozen=True)
class RunPlan:
    """What one run uses: rules from one checkout, behaviour from another (or the same).

    ``suite`` holds the rules side's cases, checks, invariance, trials and gate, with the
    behaviour side's ``target``, ``fingerprint`` and ``fingerprint_env``.
    """

    suite: SuiteConfig
    rules_root: Path
    behaviour_root: Path
    packs: dict[str, Pack]


def plan_run(config_path: Path, suite_name: str, rules_config: Path | None = None) -> RunPlan:
    config, packs = load_project(config_path)
    suite = find_suite(config, suite_name)
    root = config_root(config_path)
    if rules_config is None:
        return RunPlan(suite, root, root, packs)
    rules_loaded, _ = load_project(rules_config)
    rules = find_suite(rules_loaded, suite_name)
    behaviour = {
        "target": suite.target,
        "fingerprint": suite.fingerprint,
        "fingerprint_env": suite.fingerprint_env,
    }
    return RunPlan(rules.model_copy(update=behaviour), config_root(rules_config), root, packs)


class _ReplayOnly:
    """A target that is never called: a replay run reads the cache and nothing else.

    Using it instead of the real target means a replayed ``python`` target's module
    is never even imported.
    """

    async def call(self, case: Case, trial: int) -> CaseOutput:
        return CaseOutput(case_id=case.id, trial=trial, error=CACHE_MISS)

    async def aclose(self) -> None:
        return None


@asynccontextmanager
async def _target_for(plan: RunPlan, replay: bool) -> AsyncIterator[Target]:
    if replay:
        yield _ReplayOnly()
        return
    async with open_target(plan.suite.target, plan.behaviour_root) as target:
        yield target


async def _score(
    suite: SuiteConfig, loaded: SuiteCases, outputs: list[CaseOutput], checks: list[Check]
) -> list[CaseScore]:
    """Checks score the suite's own cases; derived cases get the invariance result only."""
    own = {c.id for c in loaded.cases}
    scores = await score_outputs(loaded.cases, [o for o in outputs if o.case_id in own], checks)
    if suite.invariance is None or not loaded.derived:
        return scores
    invariance = score_invariance(loaded.all, outputs, suite.invariance.fields)
    return merge_invariance(scores, invariance)


@dataclass(frozen=True)
class RunOptions:
    split: Split = "dev"
    replay: bool = False
    trials: int | None = None
    cache_dir: Path | None = None
    # An already opened cache (``kasauti ci`` opens it once for both sides).
    cache: Cache | None = None
    include_judge: bool = True


def _checks_for(
    plan: RunPlan, loaded: SuiteCases, pool: ClientPool, opts: RunOptions
) -> list[Check]:
    """Every check, refusing unchecked safety cases and unset judge keys before any call."""
    suite = plan.suite
    checks = build_checks(
        suite, plan.rules_root, plan.packs, pool, include_judge=opts.include_judge
    )
    unchecked = unchecked_safety(loaded.cases, checks)
    if unchecked:
        raise CliError(
            f"suite {suite.name!r}: no check applies to safety case(s) {', '.join(unchecked)}"
        )
    missing = missing_judge_keys(checks)
    if missing:
        raise CliError(
            f"suite {suite.name!r}: the judge check needs environment variable(s) "
            f"{', '.join(missing)}, which are not set"
        )
    problems = judge_preflight_problems(checks)
    if problems:
        raise CliError(f"suite {suite.name!r}: {'; '.join(problems)}")
    return checks


def _cache_for(plan: RunPlan, opts: RunOptions) -> tuple[Cache | None, str]:
    """The cache and its key, or no cache when no key can tell this tree's edits apart."""
    fingerprint = cache_fingerprint(plan.suite, plan.behaviour_root)
    if fingerprint is None:
        logger.warning(
            "the output cache is not used for this run: the tree has uncommitted changes, "
            "the suite has no fingerprint globs, and the working-tree state could not be hashed"
        )
        return None, ""
    return opts.cache or open_cache(plan.behaviour_root, opts.cache_dir), fingerprint


async def _run_plan(plan: RunPlan, opts: RunOptions) -> RunResult:
    suite = plan.suite
    require_matching_globs(suite, plan.behaviour_root)
    loaded = load_suite_cases(suite, plan.rules_root, opts.split)
    count = opts.trials if opts.trials is not None else suite.trials
    pool = ClientPool()
    try:
        checks = _checks_for(plan, loaded, pool, opts)
        cache, fingerprint = _cache_for(plan, opts)
        async with _target_for(plan, opts.replay) as target:
            outputs = await run_suite(
                suite,
                loaded.all,
                target,
                trials=count,
                concurrency=suite.target.concurrency,
                cache=cache,
                replay=opts.replay,
                fingerprint=fingerprint,
            )
        scores = await _score(suite, loaded, outputs, checks)
    finally:
        await pool.aclose()
    manifest = build_manifest(
        suite,
        opts.split,
        loaded.all,
        checks,
        target_fingerprint=suite_fingerprint(suite, plan.behaviour_root),
        trials=count,
        root=plan.behaviour_root,
    )
    return RunResult(
        manifest=manifest, outputs=outputs, scores=scores, clusters=clusters_of(loaded.all)
    )


def _is_head_path(entry: str, head_root: Path) -> bool:
    if entry == "":
        return True
    try:
        path = Path(entry).resolve()
    except (OSError, ValueError):
        return False
    cwd = Path.cwd().resolve()
    return path == cwd or path.is_relative_to(head_root.resolve())


@contextmanager
def _without_head_imports(plan: RunPlan) -> Iterator[None]:
    """On a run judged by another checkout's rules, head's directories leave ``sys.path``.

    Base's ``custom`` checks then cannot import a module of the same name from the
    head checkout (a fork) by accident or design; such an import fails closed.
    """
    if plan.rules_root == plan.behaviour_root:
        yield
        return
    saved = list(sys.path)
    sys.path[:] = [e for e in saved if not _is_head_path(e, plan.behaviour_root)]
    try:
        yield
    finally:
        sys.path[:] = saved


def run_plan(plan: RunPlan, opts: RunOptions) -> RunResult:
    """Run a planned suite. Raises ``CliError`` (exit 2) as :func:`run_once` does."""
    if opts.trials is not None and opts.trials < 1:
        raise CliError("--trials must be at least 1")
    with _without_head_imports(plan):
        return asyncio.run(_run_plan(plan, opts))


def run_once(
    config_path: Path,
    suite_name: str,
    *,
    split: Split = "dev",
    replay: bool = False,
    trials: int | None = None,
    cache_dir: Path | None = None,
    include_judge: bool = True,
) -> RunResult:
    """One run of one suite. ``replay`` makes no target calls: cache misses are errors.

    Raises ``CliError`` (exit 2) for a safety case no check applies to, for a judge
    key that is not set, and for a cache refused under GitHub Actions; config and
    case errors propagate as raised.
    """
    opts = RunOptions(
        split=split,
        replay=replay,
        trials=trials,
        cache_dir=cache_dir,
        include_judge=include_judge,
    )
    return run_plan(plan_run(config_path, suite_name), opts)


def run_ci(
    config_path: Path,
    suite_name: str,
    base_dir: Path,
    options: CiOptions | None = None,
) -> Verdict:
    """``kasauti ci`` without printing: run both sides, write the reports, return the verdict.

    See :func:`kasauti.ci.run_ci_job`, which also returns the text report and warnings.
    """
    from kasauti.ci import CiOptions, run_ci_job  # noqa: PLC0415 - ci imports this module

    return run_ci_job(config_path, suite_name, base_dir, options or CiOptions()).verdict

"""The run pipeline: config to cases, checks, target, cache, scores and a run file.

``run_once`` makes one run of one suite. ``run_ci`` runs base and head, compares
them, applies the gate and writes every report (``kasauti ci``); the base side runs
in a child process so base and head never share imported target code.
"""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
from pathlib import Path
from typing import TYPE_CHECKING

from kasauti.cache import Cache, CacheDirError, CacheTrackingError
from kasauti.checks.scoring import score_outputs
from kasauti.files import CliError
from kasauti.manifest import build_manifest, cache_fingerprint, suite_fingerprint
from kasauti.models import Case, CaseOutput, CaseScore, RunResult, Split, SuiteConfig, Verdict
from kasauti.perturb.invariance import merge_invariance, score_invariance
from kasauti.protocols import Check
from kasauti.runner import run_suite
from kasauti.targets.factory import open_target
from kasauti.wiring import (
    ClientPool,
    SuiteCases,
    build_checks,
    config_root,
    find_suite,
    load_project,
    load_suite_cases,
    unchecked_safety,
)

if TYPE_CHECKING:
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
        if shutil.which("git") is None:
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


async def _run_async(
    config_path: Path,
    suite_name: str,
    *,
    split: Split,
    replay: bool,
    trials: int | None,
    cache_dir: Path | None,
) -> RunResult:
    config, packs = load_project(config_path)
    suite = find_suite(config, suite_name)
    root = config_root(config_path)
    loaded = load_suite_cases(suite, root, split)
    pool = ClientPool()
    try:
        checks = build_checks(suite, root, packs, pool)
        unchecked = unchecked_safety(loaded.cases, checks)
        if unchecked:
            raise CliError(
                f"suite {suite.name!r}: no check applies to safety case(s) {', '.join(unchecked)}"
            )
        cache = open_cache(root, cache_dir)
        fingerprint = suite_fingerprint(suite, root)
        count = trials if trials is not None else suite.trials
        async with open_target(suite.target, root) as target:
            outputs = await run_suite(
                suite,
                loaded.all,
                target,
                trials=count,
                concurrency=suite.target.concurrency,
                cache=cache,
                replay=replay,
                fingerprint=cache_fingerprint(suite, root),
            )
        scores = await _score(suite, loaded, outputs, checks)
    finally:
        await pool.aclose()
    manifest = build_manifest(
        suite, split, loaded.all, checks, target_fingerprint=fingerprint, trials=count, root=root
    )
    return RunResult(
        manifest=manifest, outputs=outputs, scores=scores, clusters=clusters_of(loaded.all)
    )


def run_once(
    config_path: Path,
    suite_name: str,
    *,
    split: Split = "dev",
    replay: bool = False,
    trials: int | None = None,
    cache_dir: Path | None = None,
) -> RunResult:
    """One run of one suite. ``replay`` makes no target calls: cache misses are errors.

    Raises ``CliError`` (exit 2) for a safety case no check applies to, and for a
    cache refused under GitHub Actions; config and case errors propagate as raised.
    """
    if trials is not None and trials < 1:
        raise CliError("--trials must be at least 1")
    return asyncio.run(
        _run_async(
            config_path, suite_name, split=split, replay=replay, trials=trials, cache_dir=cache_dir
        )
    )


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

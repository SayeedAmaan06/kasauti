"""The fingerprint, the run manifest and the "no behaviour files changed" key.

The fingerprint follows AGENTS.md "Fingerprint": sha256 over
``loader.fingerprint(globs, root, env)`` (``env`` holding only the
``fingerprint_env`` values), the canonical ``TargetSpec`` dump without
``timeout_s``, ``retries`` and ``concurrency``, and the suite name.
"""

from __future__ import annotations

import hashlib
import logging
import math
import os
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from kasauti import __version__
from kasauti.judge.lookup import judge_checks
from kasauti.judge.rubric import load_rubric, rubric_hash
from kasauti.loader import cases_hash, fingerprint
from kasauti.models import Calibration, Case, RunManifest, Split, SuiteConfig
from kasauti.protocols import Check
from kasauti.targets.which import resolve_executable
from kasauti.util import canonical_json, sha256_hex
from kasauti.worktree import worktree_state

if TYPE_CHECKING:
    from kasauti.judge.check import JudgeCheck

logger = logging.getLogger("kasauti.manifest")

GIT_TIMEOUT_S = 30.0
UNKNOWN_SHA = "unknown"
DIRTY_SUFFIX = "+dirty"
# Run files, reports and the cache live here; they are not behaviour changes.
OWN_FILES_PATHSPEC = ":(exclude).kasauti"
_RUNTIME_ONLY = frozenset({"timeout_s", "retries", "concurrency"})
_JUDGE = "judge"
_CUSTOM = "custom"
NOT_UNDER_ROOT = "not under the project root"


def suite_fingerprint(suite: SuiteConfig, root: Path) -> str:
    """The pipeline's fingerprint of what decides the target's behaviour."""
    env = {name: os.environ.get(name, "") for name in suite.fingerprint_env}
    files = fingerprint(suite.fingerprint, root, env)
    target = suite.target.model_dump(mode="json", exclude=set(_RUNTIME_ONLY))
    payload = {"files": files, "target": target, "suite": suite.name}
    return sha256_hex(canonical_json(payload))


def _git(git: str, cwd: Path, *args: str) -> str | None:
    """``git args`` in ``cwd``: its stdout, or None when git failed or could not run."""
    try:
        done = subprocess.run(  # noqa: S603 - fixed argv, git resolved from absolute PATH entries
            [git, *args],
            cwd=cwd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=GIT_TIMEOUT_S,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        logger.debug("git %s failed: %s", args[0], type(exc).__name__)
        return None
    return done.stdout if done.returncode == 0 else None


def git_sha(cwd: Path) -> str:
    """``git rev-parse HEAD`` in ``cwd`` (``+dirty`` when files under ``cwd`` changed),
    else ``GITHUB_SHA``, else ``unknown`` (no repository).

    Kasauti's own output under ``.kasauti`` never makes the tree dirty.
    """
    # Resolved from PATH only: on Windows shutil.which would also run a checkout's git.bat.
    git = resolve_executable("git", Path.cwd(), os.environ)
    if git is not None:
        sha = (_git(git, cwd, "rev-parse", "HEAD") or "").strip()
        if sha:
            status = _git(git, cwd, "status", "--porcelain", "--", ".", OWN_FILES_PATHSPEC)
            return f"{sha}{DIRTY_SUFFIX}" if status is None or status.strip() else sha
    return os.environ.get("GITHUB_SHA") or UNKNOWN_SHA


def _judges(checks: list[Check]) -> list[JudgeCheck]:
    return judge_checks(checks)


def calibration_matches(cal: Calibration, judge: JudgeCheck) -> bool:
    """A calibration counts only for this exact rubric, model and threshold."""
    return (
        cal.rubric_hash == judge.rubric_hash
        and cal.model == judge.model
        and math.isclose(cal.threshold, judge.threshold, abs_tol=1e-9)
    )


def judge_fields(checks: list[Check]) -> dict[str, Any]:
    """The manifest keys for judge-scored metrics (AGENTS.md "Manifest keys")."""
    metrics: list[str] = []
    hashes: dict[str, str] = {}
    models: dict[str, str] = {}
    cals: dict[str, Calibration] = {}
    for judge in _judges(checks):
        metric = judge.metric
        if metric not in metrics:
            metrics.append(metric)
        hashes[metric] = judge.rubric_hash
        models[f"judge:{metric}"] = judge.model
        cal = judge.calibration
        if cal is not None and calibration_matches(cal, judge):
            cals[metric] = cal
        elif cal is not None:
            logger.warning("calibration for metric %s does not match its judge; ignored", metric)
    return {
        "judge_metrics": metrics,
        "rubric_hashes": hashes,
        "models": models,
        "calibrations": cals,
    }


def build_manifest(
    suite: SuiteConfig,
    split: Split,
    cases: list[Case],
    checks: list[Check],
    *,
    target_fingerprint: str,
    trials: int,
    root: Path,
) -> RunManifest:
    judge = judge_fields(checks)
    models: dict[str, str] = dict(judge.pop("models"))
    if suite.target.model is not None:
        models["target"] = suite.target.model
    return RunManifest(
        suite=suite.name,
        split=split,
        git_sha=git_sha(root),
        cases_hash=cases_hash(cases),
        target_fingerprint=target_fingerprint,
        models=models,
        trials=trials,
        kasauti_version=__version__,
        seed=suite.gate.seed,
        started_at=datetime.now(UTC),
        **judge,
    )


def _param_file(root: Path, value: object) -> Path | None:
    return root / value if isinstance(value, str) and value else None


def _file_digest(path: Path | None) -> str:
    """sha256 of a file's bytes, or a marker that never equals a digest."""
    if path is None:
        return "absent"
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError as exc:
        return f"unreadable: {type(exc).__name__}"


def static_rubric_hashes(suite: SuiteConfig, root: Path) -> dict[str, str]:
    """Rubric hashes read from the files the judge checks name, with no check built.

    Used for the shortcut on the base side, where building checks could import
    base code. An unreadable rubric hashes as its error, which never matches.
    """
    hashes: dict[str, str] = {}
    for spec in suite.checks:
        if spec.check != _JUDGE:
            continue
        path = _param_file(root, spec.params.get("rubric"))
        if path is None:
            hashes[spec.metric_name] = "unreadable: no rubric"
            continue
        try:
            rubric = load_rubric(path)
        except (ValueError, OSError) as exc:
            hashes[spec.metric_name] = f"unreadable: {type(exc).__name__}"
            continue
        hashes[spec.metric_name] = rubric_hash(rubric)
    return hashes


def _judge_file_digests(suite: SuiteConfig, root: Path, param: str) -> dict[str, str]:
    """The contents of each judge check's ``param`` file (``rubric`` or ``calibration``)."""
    return {
        spec.metric_name: _file_digest(_param_file(root, spec.params.get(param)))
        for spec in suite.checks
        if spec.check == _JUDGE
    }


def _module_digest(root: Path, ref: object) -> str:
    """sha256 of the file a ``module:function`` reference loads from under ``root``.

    A module that is not a file under ``root`` (installed code, a ``src/`` layout)
    hashes as ``NOT_UNDER_ROOT``: its source cannot be compared.
    """
    if not isinstance(ref, str) or ":" not in ref:
        return "absent"
    base = root.joinpath(*ref.partition(":")[0].split("."))
    for candidate in (base.with_suffix(".py"), base / "__init__.py"):
        if candidate.is_file():
            return _file_digest(candidate)
    return NOT_UNDER_ROOT


def code_digests(suite: SuiteConfig, root: Path) -> dict[str, str]:
    """The source of a ``python`` target's module and of every ``custom`` check's module.

    They run in the Kasauti process and decide results, whatever the globs say.
    """
    digests = {
        f"custom:{index}": _module_digest(root, spec.params.get("function"))
        for index, spec in enumerate(suite.checks)
        if spec.check == _CUSTOM
    }
    if suite.target.type == "python":
        digests["target"] = _module_digest(root, suite.target.function)
    return digests


def cache_fingerprint(suite: SuiteConfig, root: Path) -> str | None:
    """The fingerprint that keys the output cache, or None when no safe key exists.

    With ``fingerprint`` globs it is the suite fingerprint. Without them nothing
    says which files decide behaviour, so the checkout itself (its git commit and
    location) joins the key: base and head never share outputs, and a later
    commit never replays an earlier one's. On a dirty tree the commit alone would
    let every uncommitted edit share one key, so the working-tree state joins it
    too; when that state cannot be hashed the result is None, and the run must not
    use the cache.
    """
    base = suite_fingerprint(suite, root)
    if suite.fingerprint:
        return base
    sha = git_sha(root)
    checkout = {"sha": sha, "root": str(root.resolve())}
    if sha.endswith(DIRTY_SUFFIX):
        state = worktree_state(root)
        if state is None:
            return None
        checkout["state"] = state
    return sha256_hex(canonical_json({"fingerprint": base, "checkout": checkout}))


def behaviour_key(suite: SuiteConfig, root: Path, cases: list[Case]) -> str | None:
    """A hash of everything the shortcut compares, or None when it cannot apply.

    None when the suite names no ``fingerprint`` globs: then nothing says which
    files decide behaviour, so every pull request runs the suite. Beyond the globs it
    covers what they cannot be trusted to: the source of a ``python`` target and of
    every ``custom`` check, and the contents of every rubric and calibration file. Also
    None when such a module is not a file under ``root``, since its source cannot be
    compared. Modules those import are covered only by the globs.
    """
    if not suite.fingerprint:
        return None
    code = code_digests(suite, root)
    if NOT_UNDER_ROOT in code.values():
        # Code that runs in Kasauti but whose source cannot be found: never skip on it.
        return None
    payload = {
        "fingerprint": suite_fingerprint(suite, root),
        "cases": cases_hash(cases),
        "rubrics": static_rubric_hashes(suite, root),
        "rubric_files": _judge_file_digests(suite, root, "rubric"),
        "calibrations": _judge_file_digests(suite, root, "calibration"),
        "code": code,
        "checks": [s.model_dump(mode="json") for s in suite.checks],
        "gate": suite.gate.model_dump(mode="json"),
        "invariance": None
        if suite.invariance is None
        else suite.invariance.model_dump(mode="json"),
        "pack": suite.pack,
        "trials": suite.trials,
    }
    return sha256_hex(canonical_json(payload))

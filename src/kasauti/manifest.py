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
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from kasauti import __version__
from kasauti.judge.check import JudgeCheck
from kasauti.judge.rubric import load_rubric, rubric_hash
from kasauti.loader import cases_hash, fingerprint
from kasauti.models import Calibration, Case, RunManifest, Split, SuiteConfig
from kasauti.protocols import Check
from kasauti.util import canonical_json, sha256_hex

logger = logging.getLogger("kasauti.manifest")

GIT_TIMEOUT_S = 30.0
UNKNOWN_SHA = "unknown"
_RUNTIME_ONLY = frozenset({"timeout_s", "retries", "concurrency"})
_JUDGE = "judge"


def suite_fingerprint(suite: SuiteConfig, root: Path) -> str:
    """The pipeline's fingerprint of what decides the target's behaviour."""
    env = {name: os.environ.get(name, "") for name in suite.fingerprint_env}
    files = fingerprint(suite.fingerprint, root, env)
    target = suite.target.model_dump(mode="json", exclude=set(_RUNTIME_ONLY))
    payload = {"files": files, "target": target, "suite": suite.name}
    return sha256_hex(canonical_json(payload))


def git_sha(cwd: Path) -> str:
    """``git rev-parse HEAD`` in ``cwd``, else ``GITHUB_SHA``, else ``unknown``."""
    git = shutil.which("git")
    if git is not None:
        try:
            done = subprocess.run(  # noqa: S603 - fixed argv, git resolved from PATH
                [git, "rev-parse", "HEAD"],
                cwd=cwd,
                capture_output=True,
                text=True,
                timeout=GIT_TIMEOUT_S,
                check=False,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            logger.debug("git rev-parse failed: %s", type(exc).__name__)
        else:
            sha = done.stdout.strip()
            if done.returncode == 0 and sha:
                return sha
    return os.environ.get("GITHUB_SHA") or UNKNOWN_SHA


def _judges(checks: list[Check]) -> list[JudgeCheck]:
    return [c for c in checks if isinstance(c, JudgeCheck)]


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
        cal: Calibration | None = getattr(judge, "calibration", None)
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


def _calibration_digests(suite: SuiteConfig, root: Path) -> dict[str, str]:
    """The judge calibration files' contents: they decide whether a judge may block."""
    return {
        spec.metric_name: _file_digest(_param_file(root, spec.params.get("calibration")))
        for spec in suite.checks
        if spec.check == _JUDGE
    }


def cache_fingerprint(suite: SuiteConfig, root: Path) -> str:
    """The fingerprint that keys the output cache.

    With ``fingerprint`` globs it is the suite fingerprint. Without them nothing
    says which files decide behaviour, so the checkout itself (its git commit and
    location) joins the key: base and head never share outputs, and a later
    commit never replays an earlier one's.
    """
    base = suite_fingerprint(suite, root)
    if suite.fingerprint:
        return base
    checkout = {"sha": git_sha(root), "root": str(root.resolve())}
    return sha256_hex(canonical_json({"fingerprint": base, "checkout": checkout}))


def behaviour_key(suite: SuiteConfig, root: Path, cases: list[Case]) -> str | None:
    """A hash of everything the shortcut compares, or None when it cannot apply.

    None when the suite names no ``fingerprint`` globs: then nothing says which
    files decide behaviour, so every pull request runs the suite.
    """
    if not suite.fingerprint:
        return None
    payload = {
        "fingerprint": suite_fingerprint(suite, root),
        "cases": cases_hash(cases),
        "rubrics": static_rubric_hashes(suite, root),
        "calibrations": _calibration_digests(suite, root),
        "checks": [s.model_dump(mode="json") for s in suite.checks],
        "gate": suite.gate.model_dump(mode="json"),
        "invariance": None
        if suite.invariance is None
        else suite.invariance.model_dump(mode="json"),
        "pack": suite.pack,
        "trials": suite.trials,
    }
    return sha256_hex(canonical_json(payload))

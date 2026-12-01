"""Wire the modules together: config, packs, cases and checks for one suite.

Nothing here calls a target. The ``judge`` check is built through a class bound to
the project root, so its ``rubric`` and ``calibration`` paths resolve against the
directory holding ``kasauti.yaml`` like every other path, and its model client is
created only on the first judge call: ``validate`` needs no API key.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from kasauti.checks.registry import CHECKS, build_check
from kasauti.checks.scoring import applicable_checks
from kasauti.clients.errors import ModelClientError
from kasauti.config import ConfigError, load_config
from kasauti.judge.lookup import judge_checks
from kasauti.judge.rubric import load_rubric
from kasauti.loader import load_cases, load_invariance_cases, unmatched_globs
from kasauti.models import (
    Calibration,
    Case,
    CheckSpec,
    KasautiConfig,
    Split,
    SuiteConfig,
    check_target_url,
)
from kasauti.packs.registry import load_packs
from kasauti.protocols import Check, Pack

if TYPE_CHECKING:
    from kasauti.clients.openai_compat import OpenAICompatClient
    from kasauti.judge.check import JudgeCheck

logger = logging.getLogger("kasauti.wiring")

JUDGE = "judge"
DEFAULT_BASE_URL = "https://api.openai.com/v1"
DEFAULT_KEY_ENV = "OPENAI_API_KEY"
RUNNER_TOKEN_ENV = "GITHUB_TOKEN"  # noqa: S105 - a variable name, not a secret
RUNNER_PREFIX = "ACTIONS_"


def resolve(root: Path, value: str | Path) -> Path:
    """``value`` relative to ``root`` unless it is absolute."""
    path = Path(value)
    return path if path.is_absolute() else root / path


def config_root(config_path: Path) -> Path:
    return config_path.absolute().parent


def pack_checks(packs: Mapping[str, Pack], preferred: str | None) -> dict[str, type[Check]]:
    """Every pack's checks by name; the suite's own pack wins a name clash."""
    found: dict[str, type[Check]] = {}
    order = sorted(packs, key=lambda name: name == preferred)
    for name in order:
        found.update(packs[name].checks())
    return found


def known_checks(packs: Mapping[str, Pack]) -> set[str]:
    names = {*CHECKS, JUDGE}
    for pack in packs.values():
        names.update(pack.checks())
    return names


def load_project(config_path: Path) -> tuple[KasautiConfig, dict[str, Pack]]:
    packs = load_packs()
    return load_config(config_path, known_checks=known_checks(packs)), packs


def find_suite(config: KasautiConfig, name: str) -> SuiteConfig:
    for suite in config.suites:
        if suite.name == name:
            return suite
    known = ", ".join(s.name for s in config.suites) or "none"
    raise ValueError(f"no suite named {name!r}; known suites: {known}")


def require_matching_globs(suite: SuiteConfig, root: Path) -> None:
    """Raise ``ConfigError`` naming every ``fingerprint`` glob that matches no file.

    Such a glob hashes nothing, so two different targets would share one fingerprint:
    the "no behaviour files changed" shortcut and the cache would both trust it.
    """
    missing = unmatched_globs(suite.fingerprint, root)
    if missing:
        names = ", ".join(repr(m) for m in missing)
        raise ConfigError(
            f"suite {suite.name!r}: fingerprint glob(s) {names} match no file under {root}; "
            "fix or remove them (kasauti validate lists them)"
        )


@dataclass(frozen=True)
class SuiteCases:
    """The suite's own cases for one split, and the invariance cases derived from them."""

    cases: list[Case]
    derived: list[Case]

    @property
    def all(self) -> list[Case]:
        return [*self.cases, *self.derived]


def load_suite_cases(suite: SuiteConfig, root: Path, split: Split | None) -> SuiteCases:
    every = load_cases(resolve(root, suite.cases), None)
    cases = [c for c in every if split is None or c.split == split]
    derived: list[Case] = []
    if suite.invariance is not None:
        path = resolve(root, suite.invariance.cases)
        derived = load_invariance_cases(path, cases)
        _check_variant_sources(suite, path, {c.id for c in every})
    return SuiteCases(cases=cases, derived=derived)


def _check_variant_sources(suite: SuiteConfig, path: Path, case_ids: set[str]) -> None:
    """Count invariance cases whose source is in no split of the cases file.

    Variants of the other split are left out by design; variants of a source that no
    longer exists (renamed or deleted) are dropped, and a note says how many. When every
    variant is dropped the invariance block tests nothing: a ``ConfigError``.
    """
    variants = load_cases(path, None)
    dangling = sum(1 for v in variants if v.derived_from not in case_ids)
    if not dangling:
        return
    where = f"suite {suite.name!r}: {dangling} of {len(variants)} invariance case(s) in {path.name}"
    if dangling == len(variants):
        raise ConfigError(
            f"{where} derive from cases that are not in {suite.cases}; the invariance block "
            "tests nothing (re-run kasauti perturb)"
        )
    logger.warning("%s derive from cases that are not in %s and were dropped", where, suite.cases)


def unchecked_safety(cases: list[Case], checks: list[Check]) -> list[str]:
    """Ids of safety-tier cases to which no check applies."""
    return [c.id for c in cases if c.tier == "safety" and not applicable_checks(c, checks)]


# --------------------------------------------------------------------------
# The judge check
# --------------------------------------------------------------------------


class LazyClient:
    """A ``ModelClient`` that builds its ``OpenAICompatClient`` on the first call.

    A missing API key becomes a ``ModelClientError`` on that call, which the judge
    turns into a check error; nothing fails while the suite is only being checked.
    """

    def __init__(self, base_url: str, key_env: str) -> None:
        self._base_url = base_url
        self._key_env = key_env
        self._client: OpenAICompatClient | None = None

    def __repr__(self) -> str:
        return f"LazyClient(base_url={self._base_url!r}, key_env={self._key_env!r})"

    async def complete(
        self, model: str, system: str, user: str, *, json_schema: dict[str, Any] | None = None
    ) -> str:
        if self._client is None:
            key = os.environ.get(self._key_env)
            if not key:
                raise ModelClientError(f"environment variable {self._key_env} is not set")
            # Imported here so that only a judge call loads the HTTP client.
            from kasauti.clients.openai_compat import OpenAICompatClient  # noqa: PLC0415

            self._client = OpenAICompatClient(self._base_url, key)
        return await self._client.complete(model, system, user, json_schema=json_schema)

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()


@dataclass
class ClientPool:
    """One lazy client per (base URL, key variable), closed together at the end."""

    clients: dict[tuple[str, str], LazyClient] = field(default_factory=dict)

    def get(self, base_url: str, key_env: str) -> LazyClient:
        key = (base_url, key_env)
        if key not in self.clients:
            self.clients[key] = LazyClient(base_url, key_env)
        return self.clients[key]

    async def aclose(self) -> None:
        """Close every client; one failure neither leaks the rest nor masks the caller's error."""
        import asyncio  # noqa: PLC0415 - asyncio stays off the CLI start-up path

        results = await asyncio.gather(
            *(client.aclose() for client in self.clients.values()), return_exceptions=True
        )
        for result in results:
            if isinstance(result, BaseException):
                logger.warning("closing a judge client failed: %s", type(result).__name__)


def _text_param(spec: CheckSpec, name: str, default: str | None = None) -> str:
    value = spec.params.get(name, default)
    if not isinstance(value, str) or not value:
        raise ValueError(f"judge check needs {name!r} as a non-empty string")
    return value


def check_key_env(name: str, what: str) -> None:
    """Refuse the runner's own credentials as a model API key. Raises ``ValueError``."""
    upper = name.upper()
    if upper == RUNNER_TOKEN_ENV or upper.startswith(RUNNER_PREFIX):
        raise ValueError(f"{what} may not be {RUNNER_TOKEN_ENV} or ACTIONS_*")


def _key_env(spec: CheckSpec) -> str:
    """The judge's key variable; the runner's own credentials are never a judge key."""
    name = _text_param(spec, "api_key_env", DEFAULT_KEY_ENV)
    check_key_env(name, "judge check api_key_env")
    return name


def _base_url(spec: CheckSpec) -> str:
    """The judge's base URL, under the same rules as a target URL (https, no metadata hosts)."""
    url = _text_param(spec, "base_url", DEFAULT_BASE_URL)
    try:
        check_target_url(url)
    except ValueError as exc:
        raise ValueError(f"judge check base_url: {exc}") from None
    return url


def missing_judge_keys(checks: list[Check]) -> list[str]:
    """Key variables of built judge checks that are not set now, sorted, each once."""
    names = {getattr(c, "api_key_env", None) for c in judge_checks(checks)}
    return sorted(n for n in names if isinstance(n, str) and not os.environ.get(n))


def judge_class(root: Path, target_model: str | None, pool: ClientPool) -> type[JudgeCheck]:
    """A ``JudgeCheck`` subclass that ``build_check`` can build from the spec alone.

    The judge stack (jsonschema, the HTTP client) is imported here, so only a suite
    with a judge check loads it.
    """
    from kasauti.judge.calibration import load_calibration  # noqa: PLC0415
    from kasauti.judge.check import JudgeCheck  # noqa: PLC0415

    class BoundJudge(JudgeCheck):
        required_params = frozenset({"rubric", "model"})
        optional_params = frozenset({"base_url", "api_key_env", "threshold", "calibration"})

        def __init__(self, spec: CheckSpec) -> None:
            base_url, key_env = _base_url(spec), _key_env(spec)
            rubric = load_rubric(resolve(root, _text_param(spec, "rubric")))
            self.api_key_env = key_env
            self.base_url = base_url
            calibration: Calibration | None = None
            if spec.params.get("calibration") is not None:
                calibration = load_calibration(resolve(root, _text_param(spec, "calibration")))
            super().__init__(
                spec,
                client=pool.get(base_url, key_env),
                rubric=rubric,
                model=_text_param(spec, "model"),
                target_model=target_model,
                calibration=calibration,
            )

    return BoundJudge


def judge_preflight_problems(checks: list[Check]) -> list[str]:
    """Every judge check's ``preflight`` problems, each naming its metric."""
    return [
        f"judge check for metric {c.metric!r}: {problem}"
        for c in judge_checks(checks)
        for problem in c.preflight()
    ]


def build_checks(
    suite: SuiteConfig,
    root: Path,
    packs: Mapping[str, Pack],
    pool: ClientPool,
    *,
    include_judge: bool = True,
) -> list[Check]:
    """Build every check of the suite. Raises ``ValueError`` naming the bad check."""
    extra: dict[str, type[Check]] = pack_checks(packs, suite.pack)
    if include_judge and any(spec.check == JUDGE for spec in suite.checks):
        extra[JUDGE] = judge_class(root, suite.target.model, pool)
    built: list[Check] = []
    for index, spec in enumerate(suite.checks, start=1):
        if spec.check == JUDGE and not include_judge:
            continue
        try:
            built.append(build_check(spec, extra=extra, root=root))
        except (ValueError, TypeError, OSError, ImportError) as exc:
            raise ValueError(
                f"suite {suite.name!r}: check {index} ({spec.check!r}): {exc}"
            ) from None
    return built

"""The core check registry and ``build_check``."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from difflib import get_close_matches
from pathlib import Path
from types import MappingProxyType

from kasauti.checks.base import BaseCheck, reject_top_level_near_misses, validate_param_keys
from kasauti.checks.basic import DateEquals, Equals, MustNotClaim, NumberWithin, Regex
from kasauti.checks.confidence import Brier, SilentError
from kasauti.checks.custom import Custom
from kasauti.checks.items import ItemsMatch
from kasauti.checks.structured import JsonSchema
from kasauti.checks.trace import (
    MaxSteps,
    NoWriteWithoutApproval,
    TextNeverSent,
    ToolCalled,
    ToolNotCalled,
    ToolOrder,
)
from kasauti.models import CheckSpec
from kasauti.protocols import Check

_CORE: tuple[type[BaseCheck], ...] = (
    Equals,
    Regex,
    JsonSchema,
    NumberWithin,
    DateEquals,
    ItemsMatch,
    MustNotClaim,
    Custom,
    ToolCalled,
    ToolNotCalled,
    ToolOrder,
    NoWriteWithoutApproval,
    MaxSteps,
    TextNeverSent,
    SilentError,
    Brier,
)


CHECKS: Mapping[str, type[BaseCheck]] = MappingProxyType({cls.name: cls for cls in _CORE})


def _build_extra(factory: type[Check], spec: CheckSpec) -> Check:
    """Build a pack or judge check, refusing a class that does not produce a ``Check``.

    A class that declares ``required_params``/``optional_params`` gets the full
    param validation. One that declares neither still has near-misses of the
    top-level keys (``feild``, ``tag``, ``metrics``, ``fields``) rejected; to
    accept such a key, declare it.
    """
    declared = getattr(factory, "required_params", None), getattr(factory, "optional_params", None)
    if declared == (None, None):
        reject_top_level_near_misses(spec.check, spec.params)
    else:
        required, optional = (frozenset(d or ()) for d in declared)
        validate_param_keys(spec.check, spec.params, required, optional)
    builder: Callable[..., object] = factory
    check = builder(spec)
    if not isinstance(check, Check):
        raise TypeError(f"extra check {spec.check!r} did not build a Check")
    return check


def build_check(
    spec: CheckSpec,
    *,
    extra: Mapping[str, type[Check]] | None = None,
    root: Path | None = None,
) -> Check:
    """Build the check ``spec`` names, from the core checks or ``extra`` (pack and judge checks).

    ``root`` is the project directory (the one holding ``kasauti.yaml``); the
    ``custom`` check loads its module from there. Raises ``ValueError`` for an
    unknown name (naming the nearest valid one), for an ``extra`` name that
    shadows a core check, and for unknown, misspelt or bad params.
    """
    extra = extra or {}
    shadowed = sorted(set(extra) & set(CHECKS))
    if shadowed:
        raise ValueError(f"extra check(s) {shadowed} shadow core checks; rename them")
    core = CHECKS.get(spec.check)
    if core is not None:
        return core(spec, root=root)
    factory = extra.get(spec.check)
    if factory is None:
        known = sorted({*CHECKS, *extra})
        nearest = get_close_matches(spec.check, known, n=1)
        hint = f"did you mean {nearest[0]!r}?" if nearest else f"valid: {', '.join(known)}"
        raise ValueError(f"unknown check {spec.check!r}; {hint}")
    return _build_extra(factory, spec)

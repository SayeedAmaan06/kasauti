"""The core check registry and ``build_check``."""

from __future__ import annotations

from collections.abc import Mapping
from difflib import get_close_matches
from types import MappingProxyType
from typing import Protocol, cast

from kasauti.checks.base import BaseCheck
from kasauti.checks.basic import DateEquals, Equals, MustNotClaim, NumberWithin, Regex
from kasauti.checks.confidence import SilentError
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
)


class _CheckFactory(Protocol):
    """What every check class is: called with its spec, it returns a ``Check``."""

    def __call__(self, spec: CheckSpec) -> Check: ...


CHECKS: Mapping[str, type[Check]] = MappingProxyType({cls.name: cls for cls in _CORE})


def build_check(spec: CheckSpec, *, extra: Mapping[str, type[Check]] | None = None) -> Check:
    """Build the check ``spec`` names, from the core checks or ``extra`` (pack and judge checks).

    Raises ``ValueError`` for an unknown name (naming the nearest valid one), for
    an ``extra`` name that shadows a core check, and for bad params.
    """
    extra = extra or {}
    shadowed = sorted(set(extra) & set(CHECKS))
    if shadowed:
        raise ValueError(f"extra check(s) {shadowed} shadow core checks; rename them")
    known: dict[str, type[Check]] = {**CHECKS, **extra}
    cls = known.get(spec.check)
    if cls is None:
        nearest = get_close_matches(spec.check, list(known), n=1)
        hint = f"did you mean {nearest[0]!r}?" if nearest else f"valid: {', '.join(sorted(known))}"
        raise ValueError(f"unknown check {spec.check!r}; {hint}")
    return cast(_CheckFactory, cls)(spec)

"""Which output paths a check reads, for telling weak checks from coverage gaps."""

from __future__ import annotations

from kasauti.audit.mutators import ROOT
from kasauti.protocols import Check

# Checks in these modules read the trace, never the output, so no output mutant touches them.
TRACE_ONLY_MODULES = frozenset({"kasauti.checks.trace"})


def field_of(check: Check) -> str | None:
    """The dotted output field ``check`` reads, or ``None`` for the whole output."""
    field = getattr(getattr(check, "spec", None), "field", None)
    return field if isinstance(field, str) else None


def _scans_only(check: Check) -> bool:
    """A negative check with no field: it scans the whole output for forbidden text and
    verifies no field, so a fault it misses is a coverage gap, not a weak check."""
    return bool(getattr(check, "passes_when_absent", False)) and field_of(check) is None


def touches(check: Check, path: str) -> bool:
    """True when a fault at ``path`` lies on, under or above a field ``check`` reads.

    The caller asks only for checks that apply to the case (``check.applies``).
    """
    if type(check).__module__ in TRACE_ONLY_MODULES or _scans_only(check):
        return False
    field = field_of(check)
    if field is None or path == ROOT:
        return True
    a, b = field.split("."), path.split(".")
    shorter = min(len(a), len(b))
    return a[:shorter] == b[:shorter]

"""Number formatting for the metric table and the terminal summary."""

from __future__ import annotations

import math

from kasauti.models import COST_METRIC, LATENCY_METRIC, MetricDelta

NOT_AVAILABLE = "n/a"
UNBOUNDED = "unbounded"
# Shown when the comparison ran but no drop of any size would be caught.
NO_DETECTABLE_DROP = "none: suite too small"

# Values below this keep SIG_DIGITS significant digits instead of three decimals.
SMALL = 0.01
SIG_DIGITS = 3
# Past this many decimals a fixed-point number is unreadable; use exponent form.
MAX_DECIMALS = 12
THOUSAND = 1000
TEN = 10

# (prefix, suffix) per metric with a unit.
_UNITS: dict[str, tuple[str, str]] = {COST_METRIC: ("$", ""), LATENCY_METRIC: ("", " ms")}


def value(x: float | None, metric: str = "") -> str:
    """A metric level, formatted by magnitude, with the metric's unit if it has one."""
    return _format(x, metric, plus=False)


def signed(x: float, metric: str = "") -> str:
    """A change, with a sign unless it rounds to zero."""
    return _format(x, metric, plus=True)


def interval(low: float | None, high: float | None, metric: str = "") -> str:
    """An interval; a ``None`` side is unbounded."""
    return f"[{_bound(low, metric)}, {_bound(high, metric)}]"


def percent(p: float | None) -> str:
    if p is None or not math.isfinite(p):
        return NOT_AVAILABLE
    return f"{p:.1%}"


def detectable(d: MetricDelta) -> str:
    """The smallest drop the suite would catch, or why there is none."""
    if d.skipped_reason is not None:
        return NOT_AVAILABLE
    if d.detectable_drop is None:
        return NO_DETECTABLE_DROP
    return value(d.detectable_drop, d.metric)


def delta_interval(d: MetricDelta) -> str:
    """The interval of the change, or ``n/a`` when the comparison was skipped."""
    if d.skipped_reason is not None:
        return NOT_AVAILABLE
    return interval(d.low, d.high, d.metric)


def _bound(x: float | None, metric: str) -> str:
    return UNBOUNDED if x is None else value(x, metric)


def _format(x: float | None, metric: str, *, plus: bool) -> str:
    if x is None or not math.isfinite(x):
        return NOT_AVAILABLE
    body = _magnitude(abs(x))
    is_zero = body.strip("0.,") == ""
    sign = ""
    if x < 0 and not is_zero:
        sign = "-"
    elif plus and x > 0 and not is_zero:
        sign = "+"
    prefix, suffix = _UNITS.get(metric, ("", ""))
    return f"{sign}{prefix}{body}{suffix}"


def _magnitude(x: float) -> str:
    """Format a finite, non-negative number."""
    if x >= THOUSAND:
        return f"{x:,.0f}"
    if x >= TEN:
        return f"{x:.1f}"
    if x == 0 or x >= SMALL:
        return f"{x:.3f}"
    decimals = SIG_DIGITS - 1 - math.floor(math.log10(x))
    if decimals > MAX_DECIMALS:
        return f"{x:.{SIG_DIGITS - 1}e}"
    return f"{x:.{decimals}f}"

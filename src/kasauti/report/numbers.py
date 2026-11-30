"""Number formatting for the metric table and the terminal summary."""

from __future__ import annotations

import math

from kasauti.models import COST_METRIC, LATENCY_METRIC, LOWER_IS_BETTER, MetricDelta

NOT_AVAILABLE = "n/a"
UNBOUNDED = "unbounded"
# Shown when the comparison ran but no drop of any size would be caught.
NO_DETECTABLE_DROP = "none: suite too small"

# A rate (a metric whose levels lie in [0, 1]) always prints this many decimals, so a
# negligible change reads 0.000 rather than a long run of significant digits.
RATE_DECIMALS = 3

# Values below this keep SIG_DIGITS significant digits instead of three decimals.
SMALL = 0.01
SIG_DIGITS = 3
# Past this many decimals a fixed-point number is unreadable; use exponent form.
MAX_DECIMALS = 12
THOUSAND = 1000
TEN = 10

# (prefix, suffix) per metric with a unit.
_UNITS: dict[str, tuple[str, str]] = {COST_METRIC: ("$", ""), LATENCY_METRIC: ("", " ms")}


def is_rate(d: MetricDelta) -> bool:
    """True for a unitless metric whose levels both lie in [0, 1]."""
    return d.metric not in _UNITS and 0.0 <= d.base <= 1.0 and 0.0 <= d.head <= 1.0


def value(x: float | None, metric: str = "", *, rate: bool = False) -> str:
    """A metric level, formatted by magnitude, with the metric's unit if it has one."""
    return _format(x, metric, plus=False, rate=rate)


def signed(x: float, metric: str = "", *, rate: bool = False) -> str:
    """A change, with a sign unless it rounds to zero."""
    return _format(x, metric, plus=True, rate=rate)


def interval(low: float | None, high: float | None, metric: str = "", *, rate: bool = False) -> str:
    """An interval; a ``None`` side is unbounded."""
    return f"[{_bound(low, metric, rate)}, {_bound(high, metric, rate)}]"


def rounds_to_zero(x: float | None, *, rate: bool = False) -> bool:
    """True when ``x`` is absent or prints as zero."""
    return x is None or _is_zero(_magnitude(abs(x), rate=rate))


def percent(p: float | None) -> str:
    if p is None or not math.isfinite(p):
        return NOT_AVAILABLE
    return f"{p:.1%}"


def skipped(d: MetricDelta) -> bool:
    """True when the comparison did not run for ``d``: no change figure applies."""
    return d.skipped_reason is not None or d.n == 0


def detectable(d: MetricDelta) -> str:
    """The smallest drop (a rise, for cost and latency) the suite would catch, or why none."""
    if skipped(d):
        return NOT_AVAILABLE
    if d.detectable_drop is None:
        return NO_DETECTABLE_DROP
    return value(d.detectable_drop, d.metric, rate=is_rate(d))


def detectable_word(metric: str) -> str:
    """What the detectable figure measures for ``metric``: a drop, or a rise."""
    return "rise" if metric in LOWER_IS_BETTER else "drop"


def _bound(x: float | None, metric: str, rate: bool) -> str:
    return UNBOUNDED if x is None else value(x, metric, rate=rate)


def _is_zero(body: str) -> bool:
    return body.strip("0.,") == ""


def _format(x: float | None, metric: str, *, plus: bool, rate: bool) -> str:
    if x is None or not math.isfinite(x):
        return NOT_AVAILABLE
    body = _magnitude(abs(x), rate=rate)
    is_zero = _is_zero(body)
    sign = ""
    if x < 0 and not is_zero:
        sign = "-"
    elif plus and x > 0 and not is_zero:
        sign = "+"
    prefix, suffix = _UNITS.get(metric, ("", ""))
    return f"{sign}{prefix}{body}{suffix}"


def _magnitude(x: float, *, rate: bool = False) -> str:
    """Format a finite, non-negative number."""
    if rate:
        return f"{x:.{RATE_DECIMALS}f}"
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

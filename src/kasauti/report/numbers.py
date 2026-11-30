"""Number formatting for the metric table."""

from __future__ import annotations

import math

NOT_AVAILABLE = "n/a"


def value(x: float | None) -> str:
    """A metric level: three decimals for rates, fewer for large values like latency."""
    if x is None or not math.isfinite(x):
        return NOT_AVAILABLE
    if abs(x) >= 1000:
        return f"{x:,.0f}"
    if abs(x) >= 10:
        return f"{x:.1f}"
    return f"{x:.3f}"


def signed(x: float) -> str:
    """A change, always with its sign."""
    text = value(x)
    if text == NOT_AVAILABLE or text.startswith("-") or text.strip("0.,") == "":
        return text
    return "+" + text


def interval(low: float | None, high: float | None) -> str:
    return f"[{value(low)}, {value(high)}]"


def percent(p: float | None) -> str:
    if p is None or not math.isfinite(p):
        return NOT_AVAILABLE
    return f"{p:.1%}"

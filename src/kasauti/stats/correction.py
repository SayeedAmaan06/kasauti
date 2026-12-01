"""Scale a paired change for measured judge error, widening it for calibration noise."""

from __future__ import annotations

import math
from statistics import NormalDist

from kasauti.models import Calibration

# Pseudo-trials added to q0 and q1 before their variance is taken, as in corrected().
CAL_PSEUDO = 2.0


def _adjusted_var(rate: float, n: int) -> float:
    adj = (rate * n + CAL_PSEUDO / 2) / (n + CAL_PSEUDO)
    return adj * (1 - adj) / (n + CAL_PSEUDO)


def youden(cal: Calibration) -> float:
    """``J = q0 + q1 - 1``, the factor by which judge error shrinks a true change."""
    return cal.q0 + cal.q1 - 1


def corrected_change(
    delta: float, low: float | None, high: float | None, cal: Calibration, level: float = 0.95
) -> tuple[float, float | None, float | None]:
    """``delta / J`` and its interval, widened by the delta-method term for ``J``.

    Each half-width is ``hypot(half / J, z * |delta / J| * sd(J) / J)``, with ``q0`` and
    ``q1`` shrunk by two pseudo-labels before their variance is taken, and clipped to
    ``[-1, 1]``. A half-width that would be negative (``delta`` outside the interval)
    counts as 0. ``J`` must be positive; an unbounded interval stays unbounded (None).
    """
    j = youden(cal)
    if j <= 0:
        raise ValueError("corrected_change: the calibration must have q0 + q1 > 1")
    sd_j = math.sqrt(_adjusted_var(cal.q0, cal.n0) + _adjusted_var(cal.q1, cal.n1))
    z = NormalDist().inv_cdf(0.5 + level / 2)
    change = delta / j
    extra = z * abs(change) * sd_j / j
    if low is None or high is None:
        return change, None, None
    # A raw delta can sit outside a posterior interval on tiny or lopsided tables: a
    # negative half-width then counts as 0 rather than flipping sign when squared.
    new_low = max(-1.0, change - math.hypot(max(delta - low, 0.0) / j, extra))
    new_high = min(1.0, change + math.hypot(max(high - delta, 0.0) / j, extra))
    return change, new_low, new_high

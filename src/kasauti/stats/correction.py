"""Correct judge-scored rates and changes for measured judge error.

``corrected`` turns a raw judge pass rate into the Rogan-Gladen estimate with an
interval; ``corrected_change`` scales a paired change by ``1 / J`` and widens it for
calibration noise. Both are pure arithmetic: ``kasauti.judge.calibration`` re-exports
``corrected`` as its public home, and ``kasauti.compare`` imports it from here so the
comparison never loads the judge's HTTP and JSON Schema stack.
"""

from __future__ import annotations

import logging
import math
from statistics import NormalDist

from kasauti.models import Calibration

logger = logging.getLogger("kasauti.stats.correction")

# Pseudo-trials added to q0 and q1 before their variance is taken, as in corrected().
CAL_PSEUDO = 2.0


def _clip(value: float) -> float:
    return min(1.0, max(0.0, value))


def _adjusted(rate: float, n: int, pseudo: float) -> tuple[float, float]:
    """Shrink ``rate`` towards 1/2 with ``pseudo`` extra trials; return (rate, trials)."""
    trials = n + pseudo
    return (rate * n + pseudo / 2) / trials, trials


def check_level(level: float) -> None:
    if not 0.0 < level < 1.0:
        raise ValueError("level must lie strictly between 0 and 1")


def corrected(
    p: float, n: int, cal: Calibration, level: float = 0.95
) -> tuple[float, float, float]:
    """Bias-corrected judge rate and its interval: ``(estimate, low, high)``.

    ``p`` is the raw share of ``n`` independent units the judge passed (one unit per
    cluster, not per case-trial, or the interval is too narrow). The estimate is the
    Rogan-Gladen correction clipped to [0, 1]. The interval follows Lee et al. (2025):
    ``p`` is adjusted with ``z**2`` pseudo-trials and ``q0``, ``q1`` with two each, and
    the delta-method variance sums the three sources of error. A judge no better than
    chance (``q0 + q1 <= 1``, before or after the adjustment) cannot be corrected: the
    interval is the full [0, 1]; such a judge also fails ``judge_can_block``. The
    interval is centred on the adjusted estimate and then widened, if needed, to
    contain the reported point estimate.

    Measured coverage at level 0.95 (seeded simulations in the tests): 0.93 to 0.99
    with 50 labels per class; at the smallest calibration that can block (50 labels
    in total, 25 of each class, J near 0.5) it is 0.92 to 0.99, falling to about
    0.92 to 0.93 at true rates near 0 or 1.
    """
    if n < 1:
        raise ValueError("n must be at least 1")
    if not 0.0 <= p <= 1.0:
        raise ValueError("p must lie in [0, 1]")
    check_level(level)
    if cal.q0 + cal.q1 - 1 <= 0:
        logger.warning("judge is no better than chance; correction skipped")
        return _clip(p), 0.0, 1.0
    estimate = _clip((p + cal.q0 - 1) / (cal.q0 + cal.q1 - 1))
    z = NormalDist().inv_cdf(0.5 + level / 2)
    p_adj, n_adj = _adjusted(p, n, z * z)
    q0_adj, n0_adj = _adjusted(cal.q0, cal.n0, CAL_PSEUDO)
    q1_adj, n1_adj = _adjusted(cal.q1, cal.n1, CAL_PSEUDO)
    j_adj = q0_adj + q1_adj - 1
    if j_adj <= 0:
        return estimate, 0.0, 1.0
    centre = (p_adj + q0_adj - 1) / j_adj
    weight = _clip(centre)
    variance = (
        p_adj * (1 - p_adj) / n_adj
        + (1 - weight) ** 2 * q0_adj * (1 - q0_adj) / n0_adj
        + weight**2 * q1_adj * (1 - q1_adj) / n1_adj
    ) / j_adj**2
    half = z * math.sqrt(variance)
    low = min(_clip(centre - half), estimate)
    high = max(_clip(centre + half), estimate)
    return estimate, low, high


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

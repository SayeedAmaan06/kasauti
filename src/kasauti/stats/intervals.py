"""Confidence intervals for a single rate."""

from __future__ import annotations

import math
from statistics import NormalDist


def wilson(k: int, n: int, level: float = 0.95) -> tuple[float, float]:
    """Wilson score interval for ``k`` successes in ``n`` trials.

    Follows Bowyer et al., ICML 2025 (arXiv 2503.01747): CLT and bootstrap error bars
    are too narrow below a few hundred cases, while the Wilson interval holds its
    coverage. That is an average claim: for a fixed ``n`` Wilson coverage oscillates
    with the true rate, and at n = 30 its minimum is about 0.86 at the 95% level, so a
    particular rate can be covered less often than the nominal level.
    ``n == 0`` carries no information and returns ``(0.0, 1.0)``.

    Raises ``ValueError`` unless ``0 <= k <= n`` and ``0 < level < 1``.
    """
    if n < 0 or not 0 <= k <= n:
        raise ValueError("wilson: need 0 <= k <= n")
    if not 0.0 < level < 1.0:
        raise ValueError("wilson: level must lie strictly between 0 and 1")
    if n == 0:
        return 0.0, 1.0
    z = NormalDist().inv_cdf(0.5 + level / 2.0)
    z2 = z * z
    p = k / n
    denom = 1.0 + z2 / n
    centre = (p + z2 / (2.0 * n)) / denom
    half = z * math.sqrt(p * (1.0 - p) / n + z2 / (4.0 * n * n)) / denom
    low = 0.0 if k == 0 else max(0.0, centre - half)
    high = 1.0 if k == n else min(1.0, centre + half)
    return low, high

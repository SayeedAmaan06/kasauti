"""Reliability across repeated trials of the same case."""

from __future__ import annotations

import math


def pass_k(outcomes: list[list[bool]], k: int) -> float:
    """The pass^k estimate: the chance that ``k`` fresh trials of a case all pass.

    Follows Yao et al. 2024, tau-bench (arXiv 2406.12045). For a case with ``n`` trials
    of which ``c`` passed, the unbiased estimate is ``C(c, k) / C(n, k)``; the result is
    its mean over cases. ``pass_k(outcomes, 1)`` is the mean per-trial pass rate.

    Raises ``ValueError`` when ``outcomes`` is empty, ``k < 1``, or any case has fewer
    than ``k`` trials.
    """
    if not outcomes:
        raise ValueError("pass_k: outcomes must not be empty")
    if k < 1:
        raise ValueError("pass_k: k must be at least 1")
    if any(len(trials) < k for trials in outcomes):
        raise ValueError("pass_k: every case needs at least k trials")
    total = math.fsum(math.comb(sum(trials), k) / math.comb(len(trials), k) for trials in outcomes)
    return total / len(outcomes)

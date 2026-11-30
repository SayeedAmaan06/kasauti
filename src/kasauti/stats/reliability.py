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


def outcome_consistency(outcomes: list[list[bool]]) -> float:
    """The share of cases whose trials all agree: every trial passed or every trial failed.

    ``outcomes`` holds one list of per-trial pass results per case. A case with a single
    trial agrees with itself, so with one trial per case the result is 1.0. This is the
    ``consistency`` of the reliability rules: read it beside ``pass_k``, since a case that
    fails every trial is consistent but not reliable.

    Raises ``ValueError`` when ``outcomes`` is empty or any case has no trials.
    """
    if not outcomes:
        raise ValueError("outcome_consistency: outcomes must not be empty")
    if any(not trials for trials in outcomes):
        raise ValueError("outcome_consistency: every case needs at least one trial")
    agreeing = sum(all(trials) or not any(trials) for trials in outcomes)
    return agreeing / len(outcomes)

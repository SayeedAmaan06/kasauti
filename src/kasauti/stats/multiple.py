"""Multiple-comparison control across the gated metrics of one suite."""

from __future__ import annotations


def holm_reject(p_values: list[float], alpha: float = 0.05) -> list[bool]:
    """Holm step-down: which hypotheses to reject at family-wise error rate ``alpha``.

    Sort the ``m`` p-values ascending and reject the ``i``-th smallest (0-based) while
    ``p <= alpha / (m - i)``; stop at the first that fails. Element ``i`` of the result
    is True when hypothesis ``i`` is rejected, in input order. Equal p-values meet the
    same or looser thresholds in turn, so ties are rejected or kept together. Empty
    input gives ``[]``.

    Used for suite-level control as Miller 2024 (arXiv 2411.00640) advises when many
    comparisons are read at once, so a suite with several gated metrics keeps its
    chance of a wrong block at ``alpha``, the error target of Bowyer et al., ICML 2025
    (arXiv 2503.01747).

    The gate passes ``p = 1 - p_worse``. For a graded metric that is a permutation
    p-value; for a binary metric it is a posterior tail probability used as a p-value,
    which is not a p-value by construction. The family-wise guarantee is therefore
    approximate, and the simulation study checks it.

    Raises ``ValueError`` for p-values outside ``[0, 1]`` (or NaN) and for ``alpha``
    outside ``(0, 1)``.
    """
    if not 0.0 < alpha < 1.0:
        raise ValueError("holm_reject: alpha must lie strictly between 0 and 1")
    if not all(0.0 <= p <= 1.0 for p in p_values):
        raise ValueError("holm_reject: p-values must lie in [0, 1]")
    m = len(p_values)
    order = sorted(range(m), key=lambda i: p_values[i])
    rejected = [False] * m
    for rank, index in enumerate(order):
        if p_values[index] > alpha / (m - rank):
            break
        rejected[index] = True
    return rejected

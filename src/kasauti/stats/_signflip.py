"""One-sided sign-flip permutation test for paired differences. Private to ``kasauti.stats``.

Flipping the signs of the absolute differences ``a_i`` gives the sum ``2 P - A``, where
``A`` is the sum of all ``a_i`` and ``P`` the sum of those given a plus sign. So a flipped
sum is at most the observed sum exactly when its ``P`` is at most the observed one (the
sum of the positive differences), and the test only ever adds up subsets of ``a_i``.
"""

from __future__ import annotations

import bisect
import math
import operator
import random

# Up to this many non-zero differences every sign pattern is counted (2**16 = 65,536, as
# two halves of 256 subset sums each); above it the patterns are sampled.
EXACT_LIMIT = 16
_CHUNK_BITS = 8
# Flipped sums equal to the observed one, up to float rounding, count as "at most".
# This can only raise p, so a real gap below 1e-9 of the total errs towards passing.
_REL_TIE = 1e-9


def _subset_sums(values: list[float]) -> list[float]:
    """All ``2**len(values)`` subset sums; bit ``i`` of the index selects ``values[i]``."""
    sums = [0.0]
    for value in values:
        sums += [s + value for s in sums]
    return sums


def _exact_hits(magnitudes: list[float], bound: float) -> int:
    """Number of subsets whose sum is at most ``bound``, by meet in the middle."""
    half = len(magnitudes) // 2
    left = _subset_sums(magnitudes[:half])
    right = sorted(_subset_sums(magnitudes[half:]))
    return sum(bisect.bisect_right(right, bound - s) for s in left)


def _sampled_hits(magnitudes: list[float], bound: float, rng: random.Random, flips: int) -> int:
    """Number of ``flips`` random sign patterns whose plus-sum is at most ``bound``.

    The differences are cut into chunks of 8 with a 256-entry table of subset sums each,
    so one pattern costs one ``getrandbits`` call and one table lookup per chunk.
    """
    chunks = math.ceil(len(magnitudes) / _CHUNK_BITS)
    tables = [
        _subset_sums(magnitudes[i * _CHUNK_BITS : (i + 1) * _CHUNK_BITS]) for i in range(chunks)
    ]
    # A short last chunk has fewer than 256 sums; pad so any byte indexes it (the padded
    # high bits select magnitudes of 0).
    tables = [table * (256 // len(table)) for table in tables]
    lookup = operator.getitem
    hits = 0
    for _ in range(flips):
        pattern = rng.getrandbits(chunks * _CHUNK_BITS).to_bytes(chunks, "little")
        hits += sum(map(lookup, tables, pattern)) <= bound
    return hits


def sign_flip_p_value(diffs: list[float], rng: random.Random, flips: int) -> float:
    """One-sided p-value for "mean difference below 0" under random sign flips.

    ``p = P(flipped sum <= observed sum)``. Zero differences are dropped: they have no
    sign. Exact for 16 or fewer non-zero differences; otherwise ``(1 + hits) / (flips + 1)``
    over ``flips`` seeded patterns, which is a valid p-value at any ``flips``.
    """
    # Sorted so the sampled p-value does not depend on the order the units arrive in.
    magnitudes = sorted(abs(d) for d in diffs if d != 0.0)
    if not magnitudes:
        return 1.0
    observed = math.fsum(d for d in diffs if d > 0.0)
    bound = observed + _REL_TIE * math.fsum(magnitudes)
    if len(magnitudes) <= EXACT_LIMIT:
        return _exact_hits(magnitudes, bound) / (1 << len(magnitudes))
    return (1 + _sampled_hits(magnitudes, bound, rng, flips)) / (flips + 1)

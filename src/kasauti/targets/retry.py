"""Retry with capped exponential backoff, shared by every target type.

An attempt reports whether its failure is worth repeating (a timeout, a crash, a
5xx); a deterministic failure such as a reply that is not JSON is returned at once.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from typing import Generic, TypeVar

log = logging.getLogger("kasauti.targets.retry")

T = TypeVar("T")
Sleep = Callable[[float], Awaitable[None]]

BACKOFF_BASE_S = 0.5
BACKOFF_CAP_S = 8.0
_MAX_EXPONENT = 10


@dataclass(frozen=True)
class Attempt(Generic[T]):
    """One try: ``value`` when ``error`` is None, else an error and whether to retry it."""

    value: T | None = None
    error: str | None = None
    retryable: bool = False


def backoff_delay(attempt: int) -> float:
    """Delay before retry number ``attempt`` (0-based), capped at ``BACKOFF_CAP_S``."""
    return float(min(BACKOFF_BASE_S * (2 ** min(attempt, _MAX_EXPONENT)), BACKOFF_CAP_S))


async def with_retries(
    attempt: Callable[[], Awaitable[Attempt[T]]],
    retries: int,
    sleep: Sleep = asyncio.sleep,
) -> Attempt[T]:
    """Run ``attempt`` up to ``retries + 1`` times; the last error says how many were made."""
    attempts = retries + 1
    result: Attempt[T] = Attempt(error="no attempt made")
    for number in range(attempts):
        result = await attempt()
        if result.error is None or not result.retryable:
            return result
        if number < attempts - 1:
            log.info("retrying after %s (attempt %d of %d)", result.error, number + 1, attempts)
            await sleep(backoff_delay(number))
    if attempts > 1:
        return replace(result, error=f"{result.error} after {attempts} attempts")
    return result

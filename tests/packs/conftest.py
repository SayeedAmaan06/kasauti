"""Every pack test starts and ends with an empty discovery cache.

Tests here install throwaway packs on ``sys.path``; without the reset a cached
discovery would hide them, or leak them into later tests on the same worker.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from kasauti.packs.registry import clear_pack_cache


@pytest.fixture(autouse=True)
def _fresh_pack_discovery() -> Iterator[None]:
    clear_pack_cache()
    yield
    clear_pack_cache()

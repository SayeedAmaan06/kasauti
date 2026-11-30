import itertools
import math
import time

import pytest

from kasauti.stats.paired import paired_binary
from kasauti.stats.power import detectable_drop


def test_detectable_drop_shrinks_as_n_grows() -> None:
    # Plan test: detectable_drop shrinks as n grows.
    drops = [detectable_drop(n, 0.2) for n in (30, 60, 120, 300)]
    assert all(later < earlier for earlier, later in itertools.pairwise(drops))
    assert 0.0 < drops[-1] < drops[0] < 1.0


def test_detectable_drop_same_seed_same_result() -> None:
    assert detectable_drop(100, 0.15, seed=4) == detectable_drop(100, 0.15, seed=4)


def test_detectable_drop_grows_with_discordance_and_power() -> None:
    assert detectable_drop(200, 0.05) < detectable_drop(200, 0.3)
    assert detectable_drop(200, 0.2, power=0.5) < detectable_drop(200, 0.2, power=0.9)


def test_detectable_drop_is_fast_for_300_units() -> None:
    start = time.perf_counter()
    detectable_drop(300, 0.2)
    assert time.perf_counter() - start < 2.0


def test_detectable_drop_agrees_with_paired_binary() -> None:
    # A drop of the reported size, laid out at its expected counts, should be flagged.
    n, disc = 200, 0.2
    drop = detectable_drop(n, disc, power=0.5)
    n01 = round(n * disc / 2)
    n10 = round(n * (disc / 2 + drop))
    result = paired_binary(n - n01 - n10, n10, n01, 0, seed=0)
    assert result.p_worse >= 0.93


def test_detectable_drop_tiny_suite_is_undetectable() -> None:
    assert detectable_drop(1, 0.2) == math.inf


@pytest.mark.parametrize(
    ("n", "disc", "kwargs"),
    [
        (0, 0.2, {}),
        (10, -0.1, {}),
        (10, 1.0, {}),
        (10, 0.2, {"power": 1.0}),
        (10, 0.2, {"p_threshold": 0.0}),
        (10, 0.2, {"draws": 0}),
    ],
)
def test_detectable_drop_rejects_bad_input(n: int, disc: float, kwargs: dict[str, float]) -> None:
    with pytest.raises(ValueError, match="detectable_drop"):
        detectable_drop(n, disc, **kwargs)  # type: ignore[arg-type]

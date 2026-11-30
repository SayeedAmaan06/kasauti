"""The study's grids: the full run and the quick run used by the tests."""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction

MASTER_SEED = 20261201
TARGET_FALSE_BLOCK = 0.05
CURRENT_THRESHOLD = 0.95


def _thresholds(low: int, high: int) -> tuple[float, ...]:
    return tuple(round(k / 100, 2) for k in range(low, high + 1))


@dataclass(frozen=True)
class Grid:
    """Every axis of one study run.

    Rates are exact fractions so the sampler is exact; tolerances and thresholds are the
    floats a ``kasauti.yaml`` would hold.
    """

    name: str
    sizes: tuple[int, ...]
    drops: tuple[Fraction, ...]
    discordances: tuple[Fraction, ...]
    max_drops: tuple[float, ...]
    thresholds: tuple[float, ...]
    reps: int
    metric_counts: tuple[int, ...]
    shares: tuple[Fraction, ...]
    suite_max_drops: tuple[float, ...]
    suite_reps: int
    verify_per_size: int
    # The exact single-metric sweep (sim.exact) covers every pair of these.
    fine_sizes: tuple[int, ...]
    fine_discordances: tuple[float, ...]
    master_seed: int = MASTER_SEED

    def __post_init__(self) -> None:
        if CURRENT_THRESHOLD not in self.thresholds:
            raise ValueError("the grid must include the current threshold")
        if Fraction(0) not in self.drops:
            raise ValueError("the grid must include a true drop of 0")


FULL = Grid(
    name="full",
    sizes=(30, 50, 100, 300),
    drops=(Fraction(0), Fraction(2, 100), Fraction(5, 100), Fraction(10, 100)),
    discordances=(Fraction(4, 100), Fraction(10, 100), Fraction(20, 100)),
    max_drops=(0.0, 0.02, 0.03, 0.05),
    thresholds=_thresholds(90, 99),
    reps=20_000,
    metric_counts=(1, 5, 10, 20),
    shares=(Fraction(0), Fraction(6, 10)),
    suite_max_drops=(0.0, 0.02, 0.05),
    suite_reps=10_000,
    verify_per_size=2_000,
    fine_sizes=tuple(range(20, 301)),
    fine_discordances=tuple(round(k / 100, 2) for k in range(2, 31)),
)

QUICK = Grid(
    name="quick",
    sizes=(30, 50),
    drops=(Fraction(0), Fraction(5, 100)),
    discordances=(Fraction(4, 100), Fraction(10, 100)),
    max_drops=(0.0, 0.02),
    thresholds=(0.95, 0.97),
    reps=1_000,
    metric_counts=(1, 5),
    shares=(Fraction(0), Fraction(6, 10)),
    suite_max_drops=(0.0,),
    suite_reps=500,
    verify_per_size=12,
    fine_sizes=(20, 30, 40, 50),
    fine_discordances=(0.04, 0.1, 0.2),
)

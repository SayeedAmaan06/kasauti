"""The simulated block rates agree with exact enumeration where it is cheap."""

from __future__ import annotations

import json
import math
from pathlib import Path

import pytest

from sim import exact, shipped

SIM = Path(__file__).resolve().parents[2] / "sim"


def _exact_fixed_rate(n: int, p10: float, p01: float, max_drop: float) -> float:
    """P((n01 - n10) / n < -max_drop) under Multinomial(n; p10, p01, rest)."""
    total = 0.0
    for n10 in range(n + 1):
        for n01 in range(n - n10 + 1):
            if (n01 - n10) / n >= -max_drop:
                continue
            rest = n - n10 - n01
            coef = math.factorial(n) / (
                math.factorial(n10) * math.factorial(n01) * math.factorial(rest)
            )
            total += coef * p10**n10 * p01**n01 * (1 - p10 - p01) ** rest
    return total


@pytest.mark.parametrize(("n", "disc", "t"), [(20, 0.2, 0.95), (30, 0.1, 0.97), (25, 0.3, 0.9)])
def test_exact_evidence_rate_is_the_full_enumeration(n: int, disc: float, t: float) -> None:
    total = 0.0
    for n10 in range(n + 1):
        for n01 in range(n - n10 + 1):
            if 1.0 - shipped.p_worse(n10, n01) > 1.0 - t:
                continue
            rest = n - n10 - n01
            coef = math.comb(n, n10) * math.comb(n - n10, n01)
            total += coef * (disc / 2) ** (n10 + n01) * (1 - disc) ** rest
    assert exact.evidence_rate(n, disc, t) == pytest.approx(total, rel=1e-9)


def test_fine_sweep_reports_the_worst_point() -> None:
    sweep = exact.fine_sweep((0.95,), (20, 30), (0.1, 0.2))
    row = sweep["per_threshold"][0]  # type: ignore[index]
    rates = {(n, d): exact.evidence_rate(n, d, 0.95) for n in (20, 30) for d in (0.1, 0.2)}
    assert row["worst"] == pytest.approx(max(rates.values()), abs=1e-6)
    assert rates[(row["n"], row["discordance"])] == max(rates.values())
    assert sweep["grid"] == {"sizes": [20, 30], "discordances": [0.1, 0.2], "points": 4}


def test_quick_fixed_rule_rates_match_exact_enumeration() -> None:
    doc = json.loads((SIM / "results_quick.json").read_text(encoding="utf-8"))
    for cell in doc["single"]:
        disc, drop = float(cell["discordance"]), float(cell["drop"])
        for md, count in cell["blocks"]["fixed"].items():
            exact = _exact_fixed_rate(cell["n"], disc / 2 + drop, disc / 2, float(md))
            se = math.sqrt(exact * (1 - exact) / cell["reps"])
            # Four standard errors: 16 comparisons, each fails by chance about 1 in 16,000.
            assert count / cell["reps"] == pytest.approx(exact, abs=4 * se + 1e-9), cell

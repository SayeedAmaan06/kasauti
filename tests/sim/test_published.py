"""The published claim in sim/results.md cannot drift from the table in sim/results.json.

The recommendation is defined on point estimates: the smallest threshold at which every
no-change block rate on the grid is at most 0.05. So the check below allows no Monte
Carlo slack: the published claim is exact for the published table. The Monte Carlo
error of each rate is stated in results.md beside it.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from sim.grid import CURRENT_THRESHOLD, TARGET_FALSE_BLOCK

from sim import analysis, exact, tables

SIM = Path(__file__).resolve().parents[2] / "sim"
AGREEMENT_FLOOR = 0.995


@pytest.fixture(scope="module")
def doc() -> dict[str, Any]:
    data: dict[str, Any] = json.loads((SIM / "results.json").read_text(encoding="utf-8"))
    return data


@pytest.fixture(scope="module")
def markdown() -> str:
    return (SIM / "results.md").read_text(encoding="utf-8")


def test_published_json_is_the_full_grid(doc: dict[str, Any]) -> None:
    meta = doc["meta"]
    assert meta["grid"] == "full"
    assert meta["sizes"] == [30, 50, 100, 300]
    assert meta["metric_counts"] == [1, 5, 10, 20]
    assert meta["reps"] >= 5000
    assert meta["suite_reps"] >= 5000


def test_recommended_threshold_meets_the_target_everywhere(doc: dict[str, Any]) -> None:
    t = doc["recommendation"]["threshold"]
    assert t is not None
    single = analysis.null_rates(doc, t, suite_mode=None)
    holm = analysis.null_rates(doc, t, suite_mode="holm")
    sizes = {c["n"] for c in doc["single"]}
    counts = {c["m"] for c in doc["suite"]}
    assert sizes == {30, 50, 100, 300}
    assert counts == {1, 5, 10, 20}
    for value, where, _ in single + holm:
        assert value <= TARGET_FALSE_BLOCK, where
    fine = analysis.exact_worst(doc, t)
    assert fine is not None
    assert fine["worst"] <= TARGET_FALSE_BLOCK


def _worst_everywhere(doc: dict[str, Any], t: str) -> float:
    simulated = analysis.null_rates(doc, t, suite_mode=None)
    simulated += analysis.null_rates(doc, t, suite_mode="holm")
    fine = analysis.exact_worst(doc, t)
    return max([v for v, _, _ in simulated] + ([fine["worst"]] if fine else []))


def test_recommendation_is_the_smallest_such_threshold(doc: dict[str, Any]) -> None:
    assert analysis.recommend(doc) == doc["recommendation"]
    t = doc["recommendation"]["threshold"]
    for x in doc["meta"]["thresholds"]:
        if float(x) < float(t):
            assert _worst_everywhere(doc, x) > TARGET_FALSE_BLOCK


def test_fast_path_agrees_with_the_real_gate_on_every_sample(doc: dict[str, Any]) -> None:
    # The brief treats more than 0.5% disagreement as a finding; any disagreement at all
    # would be a fast-path bug, and the published claim is full agreement.
    for row in doc["verification"]:
        assert row["samples"] >= 2000
        assert row["agree"] / row["samples"] >= AGREEMENT_FLOOR
        assert row["disagreements"] == []
        assert row["agree"] == row["samples"]
    assert doc["meta"]["verify_metric_counts"][-1] == 20


@pytest.mark.parametrize("t", ["0.95", "0.97"])
def test_simulated_null_rates_match_the_exact_rates(doc: dict[str, Any], t: str) -> None:
    # 12 cells per threshold: four standard errors fails by chance about once in 1,300 runs.
    for cell in doc["single"]:
        if cell["drop"] != "0.00":
            continue
        sim_rate = cell["blocks"]["shipped"][t]["0.00"] / cell["reps"]
        ex = exact.grid_rate(cell["n"], cell["discordance"], t)
        se = (ex * (1 - ex) / cell["reps"]) ** 0.5
        assert abs(sim_rate - ex) <= 4 * se + 1e-9, (cell["n"], cell["discordance"])


def test_markdown_tables_are_the_json_tables(doc: dict[str, Any], markdown: str) -> None:
    now = f"{CURRENT_THRESHOLD:.2f}"
    chosen = doc["recommendation"]["threshold"]
    expected = [
        tables.verification_table(doc),
        tables.sweep_table(doc),
        tables.tolerance_table(doc, sorted({now, chosen})),
        tables.suite_table(doc, now),
        tables.suite_table(doc, chosen),
        tables.single_rule_table(doc, "shipped", chosen),
        tables.exact_check_table(doc, chosen),
        *(tables.single_rule_table(doc, rule, now) for rule in tables.RULE_NAMES),
    ]
    for table in expected:
        assert table in markdown
    assert f"Set `p_threshold` to {chosen}" in markdown
    prose = " ".join(markdown.split())  # the prose is wrapped at 88 columns
    assert "`p_worse` is the evidence that head is worse at all, not the probability" in prose
    assert "not the probability that the drop exceeds `max_drop`" in prose

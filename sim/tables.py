"""Markdown tables built from the study's JSON document. Deterministic: same JSON, same text."""

from __future__ import annotations

import itertools
from typing import Any

from sim.analysis import NO_DROP, rate
from sim.exact import grid_rate

RULE_NAMES = {
    "fixed": "(1) fixed threshold on the difference of averages",
    "clt": "(2) CLT paired test",
    "bootstrap": "(3) paired bootstrap (exact, infinite resamples)",
    "shipped": "(4) shipped rule: Dirichlet(1/2) posterior, delta < -max_drop and p_worse",
}
TOLERANCE_CASES = (("0.02", "0.02"), ("0.05", "0.05"), ("0.02", "0.03"), ("0.02", "0.05"))


def fmt(x: float) -> str:
    return f"{x:.4f}"


def _row(cells: list[str]) -> str:
    return "| " + " | ".join(cells) + " |"


def _table(head: list[str], rows: list[list[str]]) -> str:
    lines = [_row(head), _row(["---"] * len(head)), *(_row(r) for r in rows)]
    return "\n".join(lines)


def _single_index(doc: dict[str, Any]) -> dict[tuple[int, str, str], dict[str, Any]]:
    return {(c["n"], c["discordance"], c["drop"]): c for c in doc["single"]}


def single_rule_table(doc: dict[str, Any], rule: str, t: str) -> str:
    """Block rate per (size, discordance, tolerance) and true drop, for one rule."""
    meta = doc["meta"]
    index = _single_index(doc)
    head = ["n", "discordance", "max_drop"] + [
        f"drop {d} ({'false block' if d == NO_DROP else 'block'})" for d in meta["drops"]
    ]

    def value(n: int, disc: str, md: str, d: str) -> str:
        cell = index[(n, disc, d)]
        blocks = cell["blocks"][rule]
        count = blocks[md] if rule == "fixed" else blocks[t][md]
        return fmt(rate(count, cell["reps"]))

    rows = [
        [str(n), disc, md, *(value(n, disc, md, d) for d in meta["drops"])]
        for n, disc, md in itertools.product(meta["sizes"], meta["discordances"], meta["max_drops"])
    ]
    return _table(head, rows)


def tolerance_table(doc: dict[str, Any], thresholds: list[str]) -> str:
    """Shipped block rate when the true drop sits at or inside the tolerance."""
    meta = doc["meta"]
    index = _single_index(doc)
    cases = [(d, md) for d, md in TOLERANCE_CASES if d in meta["drops"] and md in meta["max_drops"]]
    head = ["n", "discordance"] + [
        f"drop {d}, max_drop {md}, p_threshold {t}" for t in thresholds for d, md in cases
    ]

    def value(n: int, disc: str, t: str, d: str, md: str) -> str:
        cell = index[(n, disc, d)]
        return fmt(rate(cell["blocks"]["shipped"][t][md], cell["reps"]))

    rows = [
        [str(n), disc, *(value(n, disc, t, d, md) for t in thresholds for d, md in cases)]
        for n, disc in itertools.product(meta["sizes"], meta["discordances"])
    ]
    return _table(head, rows)


def suite_table(doc: dict[str, Any], t: str) -> str:
    """Chance a no-change suite is blocked on any metric, with and without Holm."""
    meta = doc["meta"]
    index = {(c["n"], c["discordance"], c["share"], c["m"]): c for c in doc["suite"]}
    ms = meta["metric_counts"]
    head = ["n", "discordance", "share", "max_drop"]
    head += [f"m={m} Holm" for m in ms] + [f"m={m} no Holm" for m in ms]

    def value(key: tuple[int, str, str], md: str, mode: str, m: int) -> str:
        cell = index.get((*key, m))
        if cell is None:
            return "-"  # one metric has nothing to share: see the share 0.00 row
        return fmt(rate(cell["blocks"][mode][t][md], cell["reps"]))

    axes = itertools.product(
        meta["sizes"], meta["discordances"], meta["shares"], meta["suite_max_drops"]
    )
    rows = [
        [str(n), disc, share, md]
        + [value((n, disc, share), md, mode, m) for mode in ("holm", "no_holm") for m in ms]
        for n, disc, share, md in axes
    ]
    return _table(head, rows)


def _exact_cell(r: dict[str, Any]) -> str:
    fine = r.get("exact")
    if not fine:
        return "-"
    return f"{fmt(fine['worst'])} (n={fine['n']}, discordance={fine['discordance']})"


def sweep_table(doc: dict[str, Any]) -> str:
    rec = doc["recommendation"]
    head = [
        "p_threshold",
        "meets 5% everywhere",
        "worst single-metric false block (+2 SE)",
        "worst suite false block, Holm (+2 SE)",
        "worst suite false block, no Holm",
        "exact single-metric worst on the fine grid",
        "where the worst Holm suite is",
    ]
    rows = [
        [
            r["threshold"],
            "yes" if r["meets"] else "no",
            f"{fmt(r['single']['rate'])} ({fmt(r['single']['plus_2se'])})",
            f"{fmt(r['holm']['rate'])} ({fmt(r['holm']['plus_2se'])})",
            fmt(r["no_holm"]["rate"]),
            _exact_cell(r),
            r["holm"]["at"],
        ]
        for r in rec["per_threshold"]
    ]
    return _table(head, rows)


def exact_check_table(doc: dict[str, Any], t: str) -> str:
    """Simulated shipped false-block rate at max_drop 0 beside the exact evidence rate."""
    head = ["n", "discordance", "simulated (max_drop 0)", "exact evidence rate", "difference / SE"]
    rows: list[list[str]] = []
    for cell in doc["single"]:
        if cell["drop"] != NO_DROP:
            continue
        sim_rate = rate(cell["blocks"]["shipped"][t]["0.00"], cell["reps"])
        ex = grid_rate(cell["n"], cell["discordance"], t)
        se = (max(ex * (1 - ex), 1e-12) / cell["reps"]) ** 0.5
        z = f"{(sim_rate - ex) / se:+.2f}"
        rows.append([str(cell["n"]), cell["discordance"], fmt(sim_rate), fmt(ex), z])
    return _table(head, rows)


def verification_table(doc: dict[str, Any]) -> str:
    head = ["n", "samples", "agree", "agreement", "fast path blocks", "real gate blocks"]
    rows = [
        [
            str(v["n"]),
            str(v["samples"]),
            str(v["agree"]),
            f"{v['agree'] / v['samples']:.4%}",
            str(v["fast_blocks"]),
            str(v["real_blocks"]),
        ]
        for v in doc["verification"]
    ]
    return _table(head, rows)

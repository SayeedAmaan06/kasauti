"""Read the study's counts: false-block rates, the threshold search and its cost."""

from __future__ import annotations

import math
from typing import Any

from sim.grid import CURRENT_THRESHOLD, TARGET_FALSE_BLOCK

NO_DROP = "0.00"


def rate(count: int, reps: int) -> float:
    return count / reps


def mc_se(p: float, reps: int) -> float:
    """Binomial Monte Carlo standard error of a block rate."""
    return math.sqrt(max(p * (1.0 - p), 0.0) / reps)


def _where(cell: dict[str, Any], md: str) -> str:
    extra = f", m={cell['m']}, share={cell['share']}" if "m" in cell else ""
    return f"n={cell['n']}, discordance={cell['discordance']}, max_drop={md}{extra}"


def null_rates(
    doc: dict[str, Any], t: str, *, suite_mode: str | None
) -> list[tuple[float, str, int]]:
    """Every no-change block rate of the shipped rule at threshold ``t``.

    Each entry is ``(rate, where, replications)``. ``suite_mode`` None reads the
    single-metric grid at true drop 0; ``"holm"`` or ``"no_holm"`` the suite-level grid.
    """
    if suite_mode is None:
        cells = [c for c in doc["single"] if c["drop"] == NO_DROP]
        return [
            (rate(c, cell["reps"]), _where(cell, md), cell["reps"])
            for cell in cells
            for md, c in cell["blocks"]["shipped"][t].items()
        ]
    return [
        (rate(c, cell["reps"]), _where(cell, md), cell["reps"])
        for cell in doc["suite"]
        for md, c in cell["blocks"][suite_mode][t].items()
    ]


def _worst(rates: list[tuple[float, str, int]]) -> dict[str, Any]:
    """The largest rate, where it is, and that rate plus two Monte Carlo standard errors."""
    value, where, reps = max(rates, key=lambda r: r[0])
    return {
        "rate": round(value, 6),
        "at": where,
        "plus_2se": round(value + 2 * mc_se(value, reps), 6),
    }


def tolerated(doc: dict[str, Any], t: str) -> dict[str, Any]:
    """The largest shipped block rate for real drops the tolerance allows.

    ``inside`` covers true drops strictly below ``max_drop`` (and above 0); ``at`` covers
    true drops equal to ``max_drop``. Both are passes the gate should give.
    """
    inside: list[tuple[float, str, int]] = []
    at: list[tuple[float, str, int]] = []
    for cell in doc["single"]:
        drop = float(cell["drop"])
        for md, c in cell["blocks"]["shipped"][t].items():
            entry = (rate(c, cell["reps"]), f"drop={cell['drop']}, " + _where(cell, md), 1)
            if 0.0 < drop < float(md):
                inside.append(entry)
            elif drop > 0.0 and cell["drop"] == md:
                at.append(entry)
    return {
        "inside": _worst(inside)["rate"] if inside else None,
        "inside_at": _worst(inside)["at"] if inside else None,
        "at": _worst(at)["rate"] if at else None,
        "at_at": _worst(at)["at"] if at else None,
    }


def exact_worst(doc: dict[str, Any], t: str) -> dict[str, Any] | None:
    for row in doc.get("exact", {}).get("per_threshold", []):
        if row["threshold"] == t:
            return dict(row)
    return None


def _miss_cost(doc: dict[str, Any], chosen: str) -> dict[str, Any]:
    """How much the miss rate rises, cell by cell, moving from the current threshold."""
    current = f"{CURRENT_THRESHOLD:.2f}"
    rises: list[tuple[float, str]] = []
    for cell in doc["single"]:
        if cell["drop"] == NO_DROP:
            continue
        for md, c_now in cell["blocks"]["shipped"][current].items():
            c_new = cell["blocks"]["shipped"][chosen][md]
            where = f"drop={cell['drop']}, " + _where(cell, md)
            rises.append((rate(c_now - c_new, cell["reps"]), where))
    if not rises:
        return {"max_rise": 0.0, "mean_rise": 0.0, "at": ""}
    worst = max(rises, key=lambda r: r[0])
    return {
        "max_rise": round(worst[0], 6),
        "mean_rise": round(sum(r for r, _ in rises) / len(rises), 6),
        "at": worst[1],
    }


def recommend(doc: dict[str, Any]) -> dict[str, Any]:
    """The smallest threshold whose every no-change block rate is at most the target.

    The rule reads point estimates: single-metric cells at true drop 0 and suite cells
    with the Holm step-down, at every size, discordance, tolerance and metric count, plus
    the exact single-metric evidence rate over the fine grid (``sim.exact``). Each worst
    simulated rate is also reported with two Monte Carlo standard errors added.
    """
    per_threshold: list[dict[str, Any]] = []
    chosen: str | None = None
    for t in doc["meta"]["thresholds"]:
        single = _worst(null_rates(doc, t, suite_mode=None))
        holm = _worst(null_rates(doc, t, suite_mode="holm"))
        no_holm = _worst(null_rates(doc, t, suite_mode="no_holm"))
        fine = exact_worst(doc, t)
        rates = [single["rate"], holm["rate"]] + ([fine["worst"]] if fine else [])
        meets = max(rates) <= TARGET_FALSE_BLOCK
        per_threshold.append(
            {
                "threshold": t,
                "meets": meets,
                "single": single,
                "holm": holm,
                "no_holm": no_holm,
                "exact": fine,
            }
        )
        if meets and chosen is None:
            chosen = t
    return {
        "target": TARGET_FALSE_BLOCK,
        "threshold": chosen,
        "per_threshold": per_threshold,
        "miss_cost": _miss_cost(doc, chosen) if chosen is not None else None,
        "tolerated": tolerated(doc, chosen) if chosen is not None else None,
    }

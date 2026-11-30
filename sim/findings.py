"""The prose findings of ``results.md``, with every number read from the JSON document."""

from __future__ import annotations

from typing import Any

from sim.analysis import NO_DROP, rate
from sim.grid import CURRENT_THRESHOLD


def _null_cells(doc: dict[str, Any]) -> list[dict[str, Any]]:
    return [c for c in doc["single"] if c["drop"] == NO_DROP]


def _rates(doc: dict[str, Any], rule: str, t: str, cells: list[dict[str, Any]]) -> list[float]:
    out: list[float] = []
    for cell in cells:
        blocks = cell["blocks"][rule]
        counts = blocks.values() if rule == "fixed" else blocks[t].values()
        out += [rate(c, cell["reps"]) for c in counts]
    return out


def _span(values: list[float]) -> str:
    return f"{min(values):.4f} to {max(values):.4f}"


def _rule_lines(doc: dict[str, Any], now: str) -> list[str]:
    nulls = _null_cells(doc)
    fixed, clt = _rates(doc, "fixed", now, nulls), _rates(doc, "clt", now, nulls)
    boot, ship = _rates(doc, "bootstrap", now, nulls), _rates(doc, "shipped", now, nulls)
    gap = max(abs(a - b) for a, b in zip(clt, ship, strict=True))
    real = [c for c in doc["single"] if c["drop"] != NO_DROP]
    boot_real = _rates(doc, "bootstrap", now, real)
    ship_real = _rates(doc, "shipped", now, real)
    fewer = sum(b < s for b, s in zip(boot_real, ship_real, strict=True))
    close = (
        "With pass-or-fail units the discrete tables leave little room between them, so "
        "on this grid the posterior gains almost nothing over the CLT."
        if gap <= 0.01
        else "They differ materially in some cells; compare the two tables below."
    )
    return [
        f"- **Fixed threshold.** With no real change it blocks {_span(fixed)} of runs. "
        "A difference of two averages is not a gate.",
        f"- **CLT and the shipped rule** block {_span(clt)} and {_span(ship)} of no-change "
        f"runs at p_threshold {now}; they never differ by more than {gap:.4f} in a cell. " + close,
        f"- **Paired bootstrap** blocks {_span(boot)} of no-change runs at {now}, below "
        "the other two. A likely reason is that a resample whose mean is exactly 0 does "
        "not count as worse, and with few disagreeing units that tie is common. It "
        f"blocks fewer real drops than the shipped rule in {fewer} of {len(ship_real)} "
        "cells with a real drop, but the rules are compared at the same nominal "
        "threshold, not at the same false-block rate, so this is not a like-for-like "
        "power comparison.",
    ]


def _shipped_power(doc: dict[str, Any], t: str, drop: str) -> dict[int, list[float]]:
    out: dict[int, list[float]] = {}
    for cell in doc["single"]:
        if cell["drop"] == drop:
            r = rate(cell["blocks"]["shipped"][t]["0.00"], cell["reps"])
            out.setdefault(cell["n"], []).append(r)
    return out


def _tolerance_idle(doc: dict[str, Any], t: str) -> list[int]:
    """Sizes at which ``max_drop`` 0.05 never changes a shipped decision on the grid."""
    sizes: list[int] = []
    for n in doc["meta"]["sizes"]:
        cells = [c for c in doc["single"] if c["n"] == n]
        shipped = [c["blocks"]["shipped"][t] for c in cells]
        if all(s.get("0.05") == s["0.00"] for s in shipped):
            sizes.append(n)
    return sizes


def _weak_lines(doc: dict[str, Any], t: str) -> list[str]:
    lines: list[str] = []
    for drop in ("0.05", "0.10"):
        power = _shipped_power(doc, t, drop)
        if power:
            parts = [f"n={n}: {_span(v)}" for n, v in sorted(power.items())]
            title = "**Real drops are often missed, most of all on small suites.** "
            title = title if not lines else ""
            lines.append(
                f"- {title}A true drop of {drop} with no tolerance is blocked at "
                f"p_threshold {t} in " + "; ".join(parts) + " (over the discordance levels)."
            )
    idle = _tolerance_idle(doc, t)
    if idle:
        lines.append(
            "- **The tolerance does nothing on small suites.** At n = "
            + ", ".join(str(n) for n in idle)
            + " a `max_drop` of 0.05 never changes a decision on this grid: by the time "
            "the evidence is strong enough, the estimated drop is already past 0.05, "
            "because one unit is 1/n of the suite. Read `max_drop` there as a statement of "
            "intent, not a control."
        )
    rec = {r["threshold"]: r for r in doc["recommendation"]["per_threshold"]}
    lines.append(
        f"- **Without the step-down, suites of many metrics block often.** At "
        f"p_threshold {t} the worst no-change block rate without Holm is "
        f"{rec[t]['no_holm']['rate']:.4f} ({rec[t]['no_holm']['at']})."
    )
    lines.append(
        "- **The posterior is not a p-value.** At the current 0.95 the single-metric "
        f"false-block rate reaches {rec[f'{CURRENT_THRESHOLD:.2f}']['single']['rate']:.4f}, and "
        "with Holm the far tail (`alpha / m`) is read off the same posterior, so suites "
        "of 10 or 20 metrics can be worse than one metric alone. The recommendation "
        "fixes the level empirically; it does not make the posterior a p-value."
    )
    smallest = min(doc["meta"]["sizes"])
    small = _rates(doc, "shipped", t, [c for c in _null_cells(doc) if c["n"] == smallest])
    lines.append(
        "- **Discreteness.** Block rates jump between thresholds and between neighbouring "
        f"sizes because a small suite has few possible tables. At n={smallest} the "
        f"false-block rate at {t} is {_span(small)}: one threshold for every size means "
        "small suites run stricter than the target, which is part of the cost in power."
    )
    return lines


def render_findings(doc: dict[str, Any]) -> str:
    now = f"{CURRENT_THRESHOLD:.2f}"
    chosen = doc["recommendation"]["threshold"] or now
    parts = ["## What the four rules do", "", *_rule_lines(doc, now), ""]
    parts += ["## Where the shipped rule is weak", "", *_weak_lines(doc, chosen)]
    return "\n".join(parts)

"""Run the gate simulation study: ``python -m sim.study`` (full) or ``--quick``.

Writes ``results.json`` and ``results.md`` (``results_quick.*`` for ``--quick``) into
``--out`` (default: this folder). The JSON is byte-identical across reruns on the same
Python minor version whatever ``--workers`` is. ``results.md`` also records the wall
time and the Python patch version, which can differ between reruns. Exits 1 if the fast
path disagrees with the real gate on any verification suite (the files are still written).
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import platform
import sys
import time
from pathlib import Path
from typing import Any

from sim import analysis, engine, exact, report, shipped, verify
from sim.grid import FULL, QUICK, Grid

HERE = Path(__file__).resolve().parent
_LOG = logging.getLogger("kasauti.sim")
# ProcessPoolExecutor refuses more than 61 workers on Windows.
_MAX_WORKERS = 61 if sys.platform == "win32" else 1024

Singles = tuple[list[engine.SingleCell], list[engine.Tally]]
Suites = tuple[list[engine.SuiteCell], list[engine.FamilyTally]]
Deltas = dict[shipped.DeltaKey, float]


def _single(grid: Grid, workers: int) -> Singles:
    cells = [
        engine.SingleCell(n, d, x, grid.reps)
        for n in grid.sizes
        for d in grid.discordances
        for x in grid.drops
    ]
    tallies = engine.run_map(engine.draw_single, [(grid.master_seed, c) for c in cells], workers)
    return cells, tallies


def _suite(grid: Grid, workers: int) -> Suites:
    # With one metric, sharing difficulty between metrics means nothing: skip share > 0.
    cells = [
        engine.SuiteCell(n, d, s, m, grid.suite_reps)
        for n in grid.sizes
        for d in grid.discordances
        for s in grid.shares
        for m in grid.metric_counts
        if m > 1 or s == 0
    ]
    families = engine.run_map(engine.draw_suite, [(grid.master_seed, c) for c in cells], workers)
    return cells, families


def _deltas(grid: Grid, singles: Singles, suites: Suites, workers: int) -> Deltas:
    lowest = min(grid.thresholds)
    keys: set[shipped.DeltaKey] = set()
    for cell, tally in zip(*singles, strict=True):
        keys |= engine.needed_deltas(cell.n, (t for t, _ in tally), lowest)
    for scell, families in zip(*suites, strict=True):
        keys |= engine.needed_deltas(scell.n, (t for f, _ in families for t in f), lowest)
    return engine.compute_deltas(keys, workers)


def _verification(grid: Grid, workers: int) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for n in grid.sizes:
        jobs = [(grid.master_seed, n, i, grid.thresholds) for i in range(grid.verify_per_size)]
        outcomes = engine.run_map(verify.check_one, jobs, workers)
        disagree = [i for i, o in enumerate(outcomes) if o.fast != o.real]
        out.append(
            {
                "n": n,
                "samples": len(outcomes),
                "agree": len(outcomes) - len(disagree),
                "fast_blocks": sum(o.fast for o in outcomes),
                "real_blocks": sum(o.real for o in outcomes),
                "disagreements": disagree,
            }
        )
    return out


def _meta(grid: Grid) -> dict[str, Any]:
    return {
        "grid": grid.name,
        "python": f"{sys.version_info.major}.{sys.version_info.minor}",
        "master_seed": grid.master_seed,
        "reps": grid.reps,
        "suite_reps": grid.suite_reps,
        "verify_per_size": grid.verify_per_size,
        "verify_metric_counts": list(verify.METRIC_COUNTS),
        "gate_draws": shipped.GATE_DRAWS,
        "gate_seed": shipped.GATE_SEED,
        "sizes": list(grid.sizes),
        "drops": [engine.label(x) for x in grid.drops],
        "discordances": [engine.label(x) for x in grid.discordances],
        "max_drops": [engine.label(x) for x in grid.max_drops],
        "thresholds": [engine.label(x) for x in grid.thresholds],
        "metric_counts": list(grid.metric_counts),
        "shares": [engine.label(x) for x in grid.shares],
        "suite_max_drops": [engine.label(x) for x in grid.suite_max_drops],
    }


def _counts(
    grid: Grid, singles: Singles, suites: Suites, deltas: Deltas, workers: int
) -> tuple[list[dict[str, Any]], list[dict[str, engine.ByThreshold]]]:
    axes = engine.Axes(grid.max_drops, grid.thresholds)
    suite_axes = engine.Axes(grid.suite_max_drops, grid.thresholds)
    single_items = [(c, t, axes) for c, t in zip(*singles, strict=True)]
    suite_items = [(c, f, suite_axes) for c, f in zip(*suites, strict=True)]
    single_counts = engine.run_counts(engine.count_single, single_items, deltas, workers)
    suite_counts = engine.run_counts(engine.count_suite, suite_items, deltas, workers)
    return single_counts, suite_counts


def run(grid: Grid, workers: int) -> dict[str, Any]:
    """Every number of the study, as the JSON document that is written."""
    singles = _single(grid, workers)
    suites = _suite(grid, workers)
    deltas = _deltas(grid, singles, suites, workers)
    single_counts, suite_counts = _counts(grid, singles, suites, deltas, workers)
    doc: dict[str, Any] = {
        "meta": _meta(grid),
        "single": [
            {**_cell_fields(c), "drop": engine.label(c.drop), "blocks": b}
            for c, b in zip(singles[0], single_counts, strict=True)
        ],
        "suite": [
            {**_cell_fields(c), "share": engine.label(c.share), "m": c.m, "blocks": b}
            for c, b in zip(suites[0], suite_counts, strict=True)
        ],
        "verification": _verification(grid, workers),
        "exact": exact.fine_sweep(grid.thresholds, grid.fine_sizes, grid.fine_discordances),
    }
    doc["recommendation"] = analysis.recommend(doc)
    return doc


def _cell_fields(cell: engine.SingleCell | engine.SuiteCell) -> dict[str, Any]:
    return {"n": cell.n, "discordance": engine.label(cell.discordance), "reps": cell.reps}


def dump(doc: dict[str, Any]) -> str:
    return json.dumps(doc, indent=1, sort_keys=True) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m sim.study", description=__doc__)
    parser.add_argument("--quick", action="store_true", help="small grid, under a minute")
    parser.add_argument("--workers", type=int, default=os.cpu_count() or 1)
    parser.add_argument("--out", type=Path, default=HERE)
    args = parser.parse_args(argv)
    grid = QUICK if args.quick else FULL
    workers = min(_MAX_WORKERS, max(1, args.workers))
    start = time.perf_counter()
    doc = run(grid, workers)
    wall = time.perf_counter() - start
    stem = "results_quick" if args.quick else "results"
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / f"{stem}.json").write_text(dump(doc), encoding="utf-8", newline="\n")
    header = report.Header(python=platform.python_version(), wall_s=wall, workers=workers)
    (args.out / f"{stem}.md").write_text(report.render(doc, header), encoding="utf-8", newline="\n")
    sys.stdout.write(f"wrote {args.out / stem}.json and .md in {wall:.0f} s\n")
    bad = {v["n"]: v["disagreements"] for v in doc["verification"] if v["disagreements"]}
    if bad:
        _LOG.error("fast path disagrees with the real gate on samples %s", bad)
        sys.stderr.write(f"fast path disagrees with the real gate: {bad}\n")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

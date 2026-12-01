"""Build ``docs/results.md`` (and the results block in ``README.md``) from run files.

Results are never typed by hand. This script reads Kasauti run files and comparison
files and writes tables: per metric the value, the number of units, a 95% Wilson
interval, and the manifest hashes that identify the run.

    python scripts/build_results.py            rewrite docs/results.md and README.md
    python scripts/build_results.py --check    exit 1 if either is out of date

Today the only source is the synthetic example in ``examples/invoice-extraction/runs``.
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
from pathlib import Path

from kasauti.aggregate import metric_case_values, quality_metrics, safety_failures, to_units
from kasauti.commands_report import verdict_of
from kasauti.files import ComparisonFile, read_comparison, read_run
from kasauti.models import MetricDelta, RunManifest, RunResult
from kasauti.stats.intervals import wilson

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = Path("examples") / "invoice-extraction"
RUNS = EXAMPLE / "runs"
RESULTS = Path("docs") / "results.md"
README = Path("README.md")
START = "<!-- results:start (built by scripts/build_results.py; do not edit) -->"
END = "<!-- results:end -->"
HASH_CHARS = 12
FAULTS = (
    ("dates", "reads ambiguous numeric dates as month/day"),
    ("total", "reads the line above the total on bills with tax lines"),
    ("gstin", "invents a GSTIN on bills that print none"),
)


@dataclass(frozen=True)
class MetricRow:
    metric: str
    value: float
    n: int
    interval: tuple[float, float] | None  # None for a graded metric


def metric_rows(run: RunResult) -> list[MetricRow]:
    """Per quality metric: the mean over units, the unit count and, if binary, Wilson."""
    rows = []
    for metric in sorted(quality_metrics(run)):
        units = list(to_units(metric_case_values(run, metric), run.clusters).values())
        if not units:
            continue
        binary = all(v in (0.0, 1.0) for v in units)
        k = int(sum(units)) if binary else 0
        interval = wilson(k, len(units)) if binary else None
        rows.append(MetricRow(metric, sum(units) / len(units), len(units), interval))
    return rows


def manifest_line(label: str, manifest: RunManifest) -> str:
    return (
        f"{label}: suite `{manifest.suite}`, split `{manifest.split}`, "
        f"cases `{manifest.cases_hash[:HASH_CHARS]}`, "
        f"target `{manifest.target_fingerprint[:HASH_CHARS]}`, "
        f"trials {manifest.trials}, kasauti {manifest.kasauti_version}"
    )


def run_table(run: RunResult) -> list[str]:
    lines = ["| Metric | Value | n (units) | 95% Wilson interval |", "| --- | --- | --- | --- |"]
    for row in metric_rows(run):
        interval = (
            "graded: no Wilson interval"
            if row.interval is None
            else f"{row.interval[0]:.3f} to {row.interval[1]:.3f}"
        )
        lines.append(f"| {row.metric} | {row.value:.3f} | {row.n} | {interval} |")
    failures = safety_failures(run)
    lines += ["", f"Safety failures: {len(failures)}."]
    return lines


def _fmt_interval(d: MetricDelta) -> str:
    if d.low is None or d.high is None:
        return "none"
    return f"{d.low:+.3f} to {d.high:+.3f}"


def _fmt_drop(d: MetricDelta) -> str:
    return "none" if d.detectable_drop is None else f"{d.detectable_drop:.3f}"


def comparison_table(file: ComparisonFile) -> list[str]:
    """The gated metrics of one comparison, the verdict and its reasons."""
    verdict = verdict_of(file)
    gated = set(file.gate.metrics)
    lines = [
        f"Verdict: **{verdict.status}** (exit code {verdict.exit_code}).",
        "",
        "| Metric | Base | Head | Change | Interval | P(worse) | Detectable drop | n |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for d in sorted(file.comparison.deltas, key=lambda x: x.metric):
        if d.metric not in gated:
            continue
        lines.append(
            f"| {d.metric} | {d.base:.3f} | {d.head:.3f} | {d.delta:+.3f} | {_fmt_interval(d)} "
            f"| {d.p_worse:.3f} | {_fmt_drop(d)} | {d.n} |"
        )
    lines += ["", "Reasons:", ""]
    lines += [f"- {reason}" for reason in verdict.reasons]
    return lines


def example_section(root: Path) -> list[str]:
    runs = root / RUNS
    dev, holdout = read_run(runs / "baseline-dev.json"), read_run(runs / "baseline-holdout.json")
    lines = [
        "### Synthetic example: invoice extraction",
        "",
        "**The data is synthetic.** These numbers come from the rule-based extractor in "
        f"`{EXAMPLE.as_posix()}` reading generated bills. They show what the gate does; they "
        "say nothing about any real model or product.",
        "",
        "#### Baseline, dev split",
        "",
        manifest_line("Manifest", dev.manifest),
        "",
        *run_table(dev),
        "",
        "#### Baseline, holdout split",
        "",
        manifest_line("Manifest", holdout.manifest),
        "",
        *run_table(holdout),
    ]
    for name, title in FAULTS:
        file = read_comparison(runs / name / "cmp.json")
        lines += ["", f"#### Planted fault `{name}`: {title}", ""]
        lines += [manifest_line("Base", file.manifests["base"]), ""]
        lines += [manifest_line("Head", file.manifests["head"]), ""]
        lines += comparison_table(file)
    return lines


def results_body(root: Path = ROOT) -> str:
    """The shared results text: the synthetic example and the placeholders."""
    lines = [
        *example_section(root),
        "",
        "### FoodBooks bill reading",
        "",
        "**No numbers yet.** The FoodBooks suite has not run on labelled real bills. "
        "This section stays empty until it has, and will be built from its run files.",
        "",
        "### tdscheck ledger classifier",
        "",
        "**No numbers yet.** The tdscheck suite has not run on real ledgers. "
        "This section stays empty until it has, and will be built from its run files.",
    ]
    return "\n".join(lines) + "\n"


def results_page(root: Path = ROOT) -> str:
    header = [
        "# Results",
        "",
        "Built by `scripts/build_results.py` from the run and comparison files named below. "
        "Do not edit by hand: change the runs and rebuild. Values are means over units (a "
        "case, or a cluster of related cases); intervals are 95% Wilson intervals for binary "
        f"metrics. Hashes are the first {HASH_CHARS} characters of the manifest's cases hash "
        "and target fingerprint.",
        "",
    ]
    return "\n".join(header) + "\n" + results_body(root)


def readme_with_results(readme: str, body: str) -> str:
    """``readme`` with the text between the results markers replaced by ``body``."""
    start, end = readme.find(START), readme.find(END)
    if start < 0 or end < start:
        raise ValueError("README.md has no results markers")
    return readme[: start + len(START)] + "\n\n" + body + "\n" + readme[end:]


def _write(path: Path, text: str) -> None:
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build docs/results.md from run files.")
    parser.add_argument("--check", action="store_true", help="Fail if anything is stale.")
    args = parser.parse_args(argv)
    page = results_page()
    readme_path = ROOT / README
    readme = readme_path.read_text(encoding="utf-8")
    new_readme = readme_with_results(readme, results_body())
    results_path = ROOT / RESULTS
    current = results_path.read_text(encoding="utf-8") if results_path.is_file() else ""
    stale = [
        str(p)
        for p, old, new in ((RESULTS, current, page), (README, readme, new_readme))
        if old != new
    ]
    if args.check:
        if stale:
            sys.stderr.write(f"out of date: {', '.join(stale)}; run scripts/build_results.py\n")
            return 1
        return 0
    _write(results_path, page)
    _write(readme_path, new_readme)
    sys.stdout.write(f"wrote {RESULTS.as_posix()} and the results block in README.md\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

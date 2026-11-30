"""The 60-second demo: the gate passes an unchanged pull request and blocks two bad ones.

    python demo.py            replay the committed outputs in recorded/ (no target calls)
    python demo.py --live     call extractor.py instead, with a fresh cache

It copies this directory into a temporary base and head checkout, plants a fault in the
head copy by adding a ``--regress`` flag to the target's ``run`` line in kasauti.yaml, and
runs ``kasauti ci`` from the head copy for each case below. Then it records one run and
shows ``kasauti audit`` and ``kasauti power`` on it. Nothing in this directory is written.

Run it with the Python that has Kasauti installed (``uv run python demo.py`` in a clone).
Under ``GITHUB_ACTIONS=true`` Kasauti refuses a committed cache, so run it locally.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

EXAMPLE = Path(__file__).resolve().parent
SUITE = "invoices"
RUN_LINE = "run: python extractor.py"
CACHE_DIR = "recorded"
COPY_IGNORE = shutil.ignore_patterns(".kasauti", "__pycache__", "runs", "run.json")


@dataclass(frozen=True)
class Scenario:
    name: str
    title: str
    regress: tuple[str, ...]


SCENARIOS = (
    Scenario("unchanged", "1. A pull request that changes nothing the extractor does", ()),
    Scenario("dates", "2. A pull request that reads ambiguous dates as month/day", ("dates",)),
    Scenario("gstin", "3. A pull request that invents a GSTIN when none is printed", ("gstin",)),
)
# Every planted fault, for record.py and the tests. The demo shows the three above.
REGRESSIONS = (("dates",), ("total",), ("gstin",))


def run_line(regress: tuple[str, ...]) -> str:
    return RUN_LINE + "".join(f" --regress {name}" for name in regress)


def make_copy(dest: Path, regress: tuple[str, ...] = ()) -> Path:
    """A copy of this example at ``dest``, its target ``run`` line carrying ``regress``."""
    shutil.copytree(EXAMPLE, dest, ignore=COPY_IGNORE)
    config = dest / "kasauti.yaml"
    text = config.read_text(encoding="utf-8")
    if RUN_LINE not in text:
        raise RuntimeError(f"kasauti.yaml no longer contains {RUN_LINE!r}")
    with config.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(text.replace(RUN_LINE, run_line(regress), 1))
    return dest


def child_env() -> dict[str, str]:
    """The environment for Kasauti: UTF-8 output, and no GITHUB_ACTIONS (see the docstring)."""
    env = {k: v for k, v in os.environ.items() if k != "GITHUB_ACTIONS"}
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def kasauti(args: list[str], cwd: Path) -> int:
    """Print the command as a user would type it, run it, print its output."""
    print(f"$ kasauti {' '.join(args)}", flush=True)
    done = subprocess.run(  # noqa: S603 - our own interpreter and module, fixed argv
        [sys.executable, "-m", "kasauti", *args],
        cwd=cwd,
        env=child_env(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    print(done.stdout.rstrip())
    if done.stderr.strip():
        print(done.stderr.rstrip())
    print(f"(exit code {done.returncode})\n", flush=True)
    return done.returncode


def cache_args(live: bool) -> list[str]:
    return [] if live else ["--replay", "--cache-dir", CACHE_DIR]


def run_demo(workdir: Path, *, live: bool) -> dict[str, int]:
    """Run every scenario, then audit and power. Returns each command's exit code."""
    make_copy(workdir / "base")
    codes: dict[str, int] = {}
    for scenario in SCENARIOS:
        print(f"## {scenario.title}\n")
        head = make_copy(workdir / f"head-{scenario.name}", scenario.regress)
        args = ["ci", "--suite", SUITE, "--base-dir", "../base", *cache_args(live)]
        codes[scenario.name] = kasauti(args, head)
    print("## 4. Test the tests, and what the suite can and cannot see\n")
    base = workdir / "base"
    codes["run"] = kasauti(["run", "--suite", SUITE, "--out", "run.json", *cache_args(live)], base)
    codes["audit"] = kasauti(["audit", "--suite", SUITE, "--run", "run.json"], base)
    codes["power"] = kasauti(["power", "--suite", SUITE, "--run", "run.json"], base)
    return codes


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Show the Kasauti gate on synthetic bills.")
    parser.add_argument("--live", action="store_true", help="Call extractor.py, not the cache.")
    args = parser.parse_args(argv)
    with tempfile.TemporaryDirectory(prefix="kasauti-demo-") as tmp:
        codes = run_demo(Path(tmp), live=args.live)
    expected = {"unchanged": 0, "dates": 1, "gstin": 1, "run": 0, "audit": 0, "power": 0}
    if codes != expected:
        print(f"unexpected exit codes: {codes}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

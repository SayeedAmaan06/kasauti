"""The 60-second demo: the gate passes an unchanged pull request and blocks three bad ones.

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
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

EXAMPLE = Path(__file__).resolve().parent
SUITE = "invoices"
RUN_COMMAND = "{python} extractor.py"
RUN_LINE = f'run: "{RUN_COMMAND}"'
CACHE_DIR = "recorded"
COPY_IGNORE = shutil.ignore_patterns(".kasauti", "__pycache__", "runs", "run.json")
# A runner takes kasauti's arguments and a working directory; it returns the exit code
# and everything the command printed.
Runner = Callable[[list[str], Path], tuple[int, str]]


@dataclass(frozen=True)
class Scenario:
    name: str
    title: str
    regress: tuple[str, ...]
    exit_code: int


SCENARIOS = (
    Scenario("unchanged", "1. A pull request that changes nothing the extractor does", (), 0),
    Scenario("dates", "2. A pull request that reads ambiguous dates as month/day", ("dates",), 1),
    Scenario("total", "3. A pull request that reads the line above the total", ("total",), 1),
    Scenario("gstin", "4. A pull request that invents a GSTIN when none is printed", ("gstin",), 1),
)
REGRESSIONS = tuple(s.regress for s in SCENARIOS if s.regress)
EXPECTED_CODES = {
    **{s.name: s.exit_code for s in SCENARIOS},
    "run": 0,
    "audit": 0,
    "power": 0,
}


def run_command(regress: tuple[str, ...]) -> str:
    """The target command with ``--regress`` flags, as kasauti.yaml holds it."""
    return RUN_COMMAND + "".join(f" --regress {name}" for name in regress)


def make_copy(dest: Path, regress: tuple[str, ...] = ()) -> Path:
    """A copy of this example at ``dest``, its target ``run`` line carrying ``regress``."""
    shutil.copytree(EXAMPLE, dest, ignore=COPY_IGNORE)
    config = dest / "kasauti.yaml"
    text = config.read_text(encoding="utf-8")
    if RUN_LINE not in text:
        raise RuntimeError(f"kasauti.yaml no longer contains {RUN_LINE!r}")
    with config.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(text.replace(RUN_LINE, f'run: "{run_command(regress)}"', 1))
    return dest


def child_env() -> dict[str, str]:
    """The environment for Kasauti: UTF-8 output, and no GITHUB_ACTIONS (see the docstring)."""
    env = {k: v for k, v in os.environ.items() if k != "GITHUB_ACTIONS"}
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def subprocess_runner(args: list[str], cwd: Path) -> tuple[int, str]:
    """Run ``python -m kasauti ARGS`` in ``cwd``: what a user typing the command gets."""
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
    output = done.stdout.rstrip()
    if done.stderr.strip():
        output += "\n" + done.stderr.rstrip()
    return done.returncode, output


def cache_args(live: bool) -> list[str]:
    return [] if live else ["--replay", "--cache-dir", CACHE_DIR]


class Transcript:
    """Runs commands through a runner and keeps what a terminal would show."""

    def __init__(self, runner: Runner, echo: Callable[[str], None] | None = None) -> None:
        self.runner = runner
        self.echo = echo
        self.lines: list[str] = []
        self.codes: dict[str, int] = {}

    def _add(self, lines: list[str]) -> None:
        self.lines += lines
        if self.echo is not None:
            self.echo("\n".join(lines) + "\n")

    def heading(self, title: str) -> None:
        self._add([f"## {title}", ""])

    def kasauti(self, key: str, args: list[str], cwd: Path) -> None:
        if self.echo is not None:
            self.echo(f"$ kasauti {' '.join(args)}\n")
        code, output = self.runner(args, cwd)
        self.lines.append(f"$ kasauti {' '.join(args)}")
        self._add([output.rstrip(), f"(exit code {code})", ""])
        self.codes[key] = code

    def text(self) -> str:
        return "\n".join(self.lines) + "\n"


def run_demo(
    workdir: Path,
    *,
    live: bool,
    runner: Runner = subprocess_runner,
    echo: Callable[[str], None] | None = None,
) -> Transcript:
    """Run every scenario, then run, audit and power, in copies under ``workdir``."""
    show = Transcript(runner, echo)
    base = make_copy(workdir / "base")
    for scenario in SCENARIOS:
        show.heading(scenario.title)
        head = make_copy(workdir / f"head-{scenario.name}", scenario.regress)
        args = ["ci", "--suite", SUITE, "--base-dir", "../base", *cache_args(live)]
        show.kasauti(scenario.name, args, head)
    show.heading("5. Test the tests, and what the suite can and cannot see")
    show.kasauti("run", ["run", "--suite", SUITE, "--out", "run.json", *cache_args(live)], base)
    show.kasauti("audit", ["audit", "--suite", SUITE, "--run", "run.json"], base)
    show.kasauti("power", ["power", "--suite", SUITE, "--run", "run.json"], base)
    return show


def _echo(text: str) -> None:
    sys.stdout.write(text)
    sys.stdout.flush()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Show the Kasauti gate on synthetic bills.")
    parser.add_argument("--live", action="store_true", help="Call extractor.py, not the cache.")
    args = parser.parse_args(argv)
    with tempfile.TemporaryDirectory(prefix="kasauti-demo-") as tmp:
        show = run_demo(Path(tmp), live=args.live, echo=_echo)
    if show.codes != EXPECTED_CODES:
        sys.stderr.write(f"unexpected exit codes: {show.codes}\n")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

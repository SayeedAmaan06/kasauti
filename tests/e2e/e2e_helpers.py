"""Shared helpers for the end-to-end tests: the toy suite in a temp dir, driven by the CLI."""

from __future__ import annotations

import shutil
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml
from typer.testing import CliRunner, Result

from kasauti.cli import app

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"
LEAKED = ("ABCDE1234F", "customer PAN")

# Leaves one file per call (concurrent appends to one file can lose lines on Windows),
# then answers as the toy target does.
COUNTING_TARGET = """\
import sys
import uuid
from pathlib import Path

calls = Path(__file__).parent / "calls"
calls.mkdir(exist_ok=True)
(calls / uuid.uuid4().hex).write_text("call", encoding="utf-8")

import toy_target

raise SystemExit(toy_target.main(sys.argv[1:]))
"""


@dataclass(frozen=True)
class Toy:
    """One copy of the toy suite."""

    root: Path

    @property
    def config(self) -> Path:
        return self.root / "kasauti.yaml"

    def calls(self) -> int:
        calls = self.root / "calls"
        return len(list(calls.iterdir())) if calls.is_dir() else 0

    def suite(self) -> dict[str, Any]:
        data = yaml.safe_load(self.config.read_text(encoding="utf-8"))
        suite: dict[str, Any] = data["suites"][0]
        return suite

    def write_suite(self, suite: dict[str, Any]) -> None:
        text = yaml.safe_dump({"schema_version": 1, "suites": [suite]}, sort_keys=False)
        self.config.write_text(text, encoding="utf-8", newline="\n")

    def edit(self, **changes: Any) -> None:
        suite = self.suite()
        for key, value in changes.items():
            if value is None:
                suite.pop(key, None)
            else:
                suite[key] = value
        self.write_suite(suite)


def run_line(args: str = "", script: str = "count_target.py") -> str:
    return f'"{sys.executable}" {script} {args}'.strip()


def make_toy(root: Path, args: str = "") -> Toy:
    root.mkdir(parents=True, exist_ok=True)
    for name in ("toy_target.py", "toy_cases.jsonl"):
        shutil.copyfile(FIXTURES / name, root / name)
    (root / "count_target.py").write_text(COUNTING_TARGET, encoding="utf-8", newline="\n")
    toy = Toy(root)
    suite = yaml.safe_load((FIXTURES / "kasauti.yaml").read_text(encoding="utf-8"))["suites"][0]
    suite["target"] = {"type": "command", "run": run_line(args), "timeout_s": 60}
    toy.write_suite(suite)
    return toy


def invoke(*args: str) -> Result:
    return CliRunner().invoke(app, list(args), catch_exceptions=False)


def assert_no_leak(result: Result) -> None:
    text = result.stdout + result.stderr
    for marker in LEAKED:
        assert marker not in text
    assert "Traceback" not in text

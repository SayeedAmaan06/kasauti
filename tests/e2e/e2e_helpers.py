"""Shared helpers for the end-to-end tests: the toy suite in a temp dir, driven by the CLI.

The toy runs as an in-process ``python`` target by default, which keeps the suite
fast; ``make_toy(..., kind="command")`` gives the real ``command`` target on an
eight-case copy of the toy, which one test per behaviour that depends on child
processes uses.
"""

from __future__ import annotations

import json
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import yaml
from typer.testing import CliRunner, Result

from kasauti.cli import app

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"
LEAKED = ("ABCDE1234F", "customer PAN")
TOY_CASES = 42
# The command toy keeps this many quality cases (plus the two safety cases).
SMALL_QUALITY = 6
Kind = Literal["python", "command"]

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

# The same toy as an in-process python target: one function per behaviour.
PYTHON_TARGET = """\
import json
import uuid
from pathlib import Path

import toy_target

_HERE = Path(__file__).parent
_REGRESSED = toy_target.regressed_keys(0.2)


def _count():
    calls = _HERE / "calls"
    calls.mkdir(exist_ok=True)
    (calls / uuid.uuid4().hex).write_text("call", encoding="utf-8")


def ok(case_input):
    _count()
    return toy_target.respond(case_input)


def regress(case_input):
    _count()
    return toy_target.respond(case_input, regressed=_REGRESSED)


def leak(case_input):
    _count()
    return toy_target.respond(case_input, leak=True)


def pad(case_input):
    _count()
    data = dict(case_input)
    padded = data.pop("pad", None)
    out = toy_target.respond(data)
    if padded is not None:
        out["answer"] += 1
    return out
"""

COMMAND_ARGS = {"ok": "", "regress": "--regress 0.2", "leak": "--leak"}


def run_line(args: str = "", script: str = "count_target.py") -> str:
    return f'"{sys.executable}" {script} {args}'.strip()


@dataclass(frozen=True)
class Toy:
    """One copy of the toy suite."""

    root: Path
    kind: Kind = "python"

    @property
    def config(self) -> Path:
        return self.root / "kasauti.yaml"

    def case_count(self) -> int:
        lines = (self.root / "toy_cases.jsonl").read_text(encoding="utf-8").splitlines()
        return sum(1 for line in lines if line.strip())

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

    def target(self, behaviour: str = "ok") -> dict[str, Any]:
        """The target spec for ``ok``, ``regress``, ``leak`` (or ``pad``, python only)."""
        if self.kind == "python":
            return {"type": "python", "function": f"toy_py:{behaviour}", "timeout_s": 60}
        return {"type": "command", "run": run_line(COMMAND_ARGS[behaviour]), "timeout_s": 60}

    def use(self, behaviour: str) -> None:
        self.edit(target=self.target(behaviour))


def _keep_small(cases: Path) -> None:
    """Six quality cases and both safety cases: one child process per case stays cheap."""
    rows = [json.loads(line) for line in cases.read_text(encoding="utf-8").splitlines() if line]
    quality = [r for r in rows if r.get("tier", "quality") == "quality"][:SMALL_QUALITY]
    safety = [r for r in rows if r.get("tier") == "safety"]
    text = "".join(json.dumps(r) + "\n" for r in quality + safety)
    cases.write_text(text, encoding="utf-8", newline="\n")


def make_toy(root: Path, kind: Kind = "python") -> Toy:
    root.mkdir(parents=True, exist_ok=True)
    for name in ("toy_target.py", "toy_cases.jsonl"):
        shutil.copyfile(FIXTURES / name, root / name)
    (root / "count_target.py").write_text(COUNTING_TARGET, encoding="utf-8", newline="\n")
    (root / "toy_py.py").write_text(PYTHON_TARGET, encoding="utf-8", newline="\n")
    if kind == "command":
        _keep_small(root / "toy_cases.jsonl")
    toy = Toy(root, kind)
    suite = yaml.safe_load((FIXTURES / "kasauti.yaml").read_text(encoding="utf-8"))["suites"][0]
    suite["target"] = toy.target()
    suite["fingerprint"] = ["toy_target.py", "toy_py.py"]
    toy.write_suite(suite)
    return toy


def invoke(*args: str) -> Result:
    return CliRunner().invoke(app, list(args), catch_exceptions=False)


def assert_no_leak(result: Result) -> None:
    text = result.stdout + result.stderr
    for marker in LEAKED:
        assert marker not in text
    assert "Traceback" not in text

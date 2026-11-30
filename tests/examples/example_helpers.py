"""Shared helpers for the tests of ``examples/invoice-extraction``.

The example's scripts are loaded by path, not as a package. Every test that runs
Kasauti works in its own copy of the example under ``tmp_path``, so tests can run in
parallel with ``-n``.
"""

from __future__ import annotations

import importlib.util
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[2]
EXAMPLE = ROOT / "examples" / "invoice-extraction"
SUBPROCESS_TIMEOUT_S = 300
_HEX = re.compile(r"\b[0-9a-f]{12,64}\b")
_MS = re.compile(r"-?\d+(\.\d+)? ms\b")
_TMP = re.compile(r"\S*kasauti-demo-\S*")


def _load(module_name: str, path: Path) -> ModuleType:
    if module_name in sys.modules:
        return sys.modules[module_name]
    spec = importlib.util.spec_from_file_location(module_name, path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


def load_example(name: str) -> ModuleType:
    """Import ``examples/invoice-extraction/<name>.py`` under a private module name."""
    return _load(f"kasauti_example_{name}", EXAMPLE / f"{name}.py")


def load_script(name: str) -> ModuleType:
    """Import ``scripts/<name>.py`` under a private module name."""
    return _load(f"kasauti_examples_script_{name}", ROOT / "scripts" / f"{name}.py")


def child_env() -> dict[str, str]:
    """UTF-8 output and no GITHUB_ACTIONS: a committed cache is refused under Actions."""
    env = {k: v for k, v in os.environ.items() if k != "GITHUB_ACTIONS"}
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def run(argv: list[str], cwd: Path, stdin: bytes | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        argv,
        cwd=cwd,
        env=child_env(),
        input=None if stdin is None else stdin.decode("utf-8"),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=SUBPROCESS_TIMEOUT_S,
        check=False,
    )


def kasauti(args: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return run([sys.executable, "-m", "kasauti", *args], cwd)


@dataclass(frozen=True)
class CliResult:
    exit_code: int
    output: str


def cli(args: list[str], cwd: Path, monkeypatch: pytest.MonkeyPatch) -> CliResult:
    """``kasauti ARGS`` in this process, from ``cwd``, without GITHUB_ACTIONS.

    In-process saves a Kasauti import per command, which is most of a command's time.
    """
    from typer.testing import CliRunner

    from kasauti.cli import app

    monkeypatch.chdir(cwd)
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    result = CliRunner().invoke(app, args, terminal_width=200)
    return CliResult(result.exit_code, result.output)


def normalise(line: str) -> str:
    """A line with temp paths, hashes and timings replaced, and trailing space removed."""
    line = _TMP.sub("<tmp>", line)
    line = _HEX.sub("<hash>", line)
    return _MS.sub("<n> ms", line).rstrip()

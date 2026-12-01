"""Fixtures for the example tests; makes ``example_helpers`` importable under importlib mode."""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path
from types import ModuleType

import pytest

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from example_helpers import EXAMPLE, DemoRun, load_example, load_script, run, shared_dir  # noqa: E402


@pytest.fixture(scope="session")
def demo() -> ModuleType:
    return load_example("demo")


@pytest.fixture(scope="session")
def extractor() -> ModuleType:
    return load_example("extractor")


@pytest.fixture(scope="session")
def make_bills() -> ModuleType:
    return load_example("make_bills")


@pytest.fixture(scope="session")
def build_results() -> ModuleType:
    return load_script("build_results")


@pytest.fixture(scope="session")
def demo_run(tmp_path_factory: pytest.TempPathFactory) -> DemoRun:
    """``python demo.py`` run once, as the README tells a reader to, for every test.

    The run happens in a copy of the example. Under xdist the first worker to need it runs
    it and the others wait, so the whole session pays for one demo.
    """

    def build(root: Path) -> None:
        copy = root / "example"
        shutil.copytree(EXAMPLE, copy, ignore=shutil.ignore_patterns(".kasauti", "__pycache__"))
        done = run([sys.executable, "demo.py"], copy)
        (root / "transcript.txt").write_text(done.stdout, encoding="utf-8")
        (root / "stderr.txt").write_text(done.stderr, encoding="utf-8")
        (root / "returncode.txt").write_text(str(done.returncode), encoding="utf-8")

    # Under xdist each worker's base temp sits inside the session's own directory.
    base = tmp_path_factory.getbasetemp()
    shared = base.parent if os.environ.get("PYTEST_XDIST_WORKER") else base
    root = shared_dir(shared, "demo-run", build)
    return DemoRun(
        transcript=(root / "transcript.txt").read_text(encoding="utf-8"),
        stderr=(root / "stderr.txt").read_text(encoding="utf-8"),
        returncode=int((root / "returncode.txt").read_text(encoding="utf-8")),
    )

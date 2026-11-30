"""Fixtures for the example tests; makes ``example_helpers`` importable under importlib mode."""

from __future__ import annotations

import sys
from pathlib import Path
from types import ModuleType

import pytest

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from example_helpers import load_example, load_script  # noqa: E402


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

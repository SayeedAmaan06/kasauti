"""Shared fixtures for the repository tests: the scripts in ``scripts/``, loaded by path."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _load_script(name: str) -> ModuleType:
    """Import ``scripts/<name>.py`` as a module without making ``scripts`` a package."""
    path = ROOT / "scripts" / f"{name}.py"
    module_name = f"kasauti_scripts_{name}"
    spec = importlib.util.spec_from_file_location(module_name, path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="session")
def root() -> Path:
    return ROOT


@pytest.fixture(scope="session")
def export_schemas() -> ModuleType:
    return _load_script("export_schemas")


@pytest.fixture(scope="session")
def public_api() -> ModuleType:
    return _load_script("public_api")

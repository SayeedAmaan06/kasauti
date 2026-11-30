"""Make ``action_helpers`` importable under --import-mode=importlib, and share fixtures."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from action_helpers import make_two_commit_repo  # noqa: E402


@pytest.fixture
def two_commit_repo(tmp_path: Path) -> Path:
    return make_two_commit_repo(tmp_path)

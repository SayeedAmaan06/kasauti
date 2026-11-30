"""Fixtures for the command-line unit tests."""

from __future__ import annotations

import pytest

_CI_VARS = (
    "GITHUB_ACTIONS",
    "GITHUB_TOKEN",
    "GITHUB_STEP_SUMMARY",
    "GITHUB_REPOSITORY",
    "GITHUB_SHA",
)


@pytest.fixture(autouse=True)
def _no_ci_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """On a real runner these would reach the job summary, the token or the cache guard."""
    for name in _CI_VARS:
        monkeypatch.delenv(name, raising=False)

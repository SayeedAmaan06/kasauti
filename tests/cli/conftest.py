"""Fixtures for the command-line unit tests."""

from __future__ import annotations

import logging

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


@pytest.fixture(autouse=True)
def _quiet_kasauti_logger() -> None:
    """A ``-v`` run earlier in this worker must not leave debug logging on for the next test."""
    logging.getLogger("kasauti").setLevel(logging.WARNING)

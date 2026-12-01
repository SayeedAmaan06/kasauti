"""Fixtures for the end-to-end tests; makes ``e2e_helpers`` importable under importlib mode."""

from __future__ import annotations

import socket
import sys
from pathlib import Path
from typing import Any

import pytest

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from e2e_helpers import Toy, invoke, make_toy  # noqa: E402


@pytest.fixture
def toy(tmp_path: Path) -> Toy:
    return make_toy(tmp_path / "head")


@pytest.fixture
def base_toy(tmp_path: Path) -> Toy:
    return make_toy(tmp_path / "base")


@pytest.fixture
def command_toy(tmp_path: Path) -> Toy:
    return make_toy(tmp_path / "head", kind="command")


@pytest.fixture
def command_base_toy(tmp_path: Path) -> Toy:
    return make_toy(tmp_path / "base", kind="command")


def _base_in_process(
    argv: list[str], cwd: Path, env: dict[str, str], timeout_s: float
) -> tuple[int | None, str]:
    """``kasauti ci``'s base child, run in this process: the same command line, minus startup.

    Starting a Python child costs seconds here; only the tests on the real ``command``
    target (and the unit tests of ``_run_child``) pay for the real child.
    """
    assert argv[1:4] == ["-P", "-m", "kasauti"]
    result = invoke(*argv[4:])
    return result.exit_code, result.stderr


@pytest.fixture(autouse=True)
def _fast_base_side(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    if {"command_toy", "command_base_toy"} & set(request.fixturenames):
        return
    monkeypatch.setattr("kasauti.ci._run_child", _base_in_process)


@pytest.fixture(autouse=True)
def _no_stale_toy_modules(monkeypatch: pytest.MonkeyPatch) -> None:
    """Forget toy modules another test imported from ``fixtures/`` (contracts does).

    The python target evicts modules loaded from other target roots, but not ones
    imported from elsewhere, so a stale ``toy_target`` would stand in for the toy copy's
    own (edited) file. A real run is a fresh process and never sees one.
    """
    for name in ("toy_target", "toy_py", "count_target", "make_runs"):
        monkeypatch.delitem(sys.modules, name, raising=False)


def _is_loopback(address: Any) -> bool:
    if isinstance(address, tuple) and address:
        return str(address[0]) in {"127.0.0.1", "::1", "localhost"}
    return False


@pytest.fixture
def no_network(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """Refuse every non-loopback connect; asyncio on Windows needs loopback socketpairs."""
    attempts: list[Any] = []
    real_connect = socket.socket.connect

    def guarded(self: socket.socket, address: Any) -> None:
        if not _is_loopback(address):
            attempts.append(address)
            raise OSError("network access is blocked in this test")
        real_connect(self, address)

    monkeypatch.setattr(socket.socket, "connect", guarded)
    return attempts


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

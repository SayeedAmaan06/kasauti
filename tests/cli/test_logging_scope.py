"""The CLI callback's logging set-up never outlives the command, on any exit path."""

from __future__ import annotations

import logging
from pathlib import Path

import pytest
from typer.testing import CliRunner

from kasauti.cli import app

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"
LOGGER = logging.getLogger("kasauti")


def _state() -> tuple[int, list[logging.Handler]]:
    return LOGGER.level, list(LOGGER.handlers)


@pytest.mark.parametrize(
    ("args", "code"),
    [
        (["-v", "validate", "--config", str(FIXTURES / "kasauti.yaml")], 0),
        (["-v", "gate", "--comparison", "no-such-cmp.json"], 2),
        (["-v", "report", "--comparison", "x.json", "--format", "html"], 2),
        (["validate", "--config", str(FIXTURES / "kasauti.yaml")], 0),
    ],
)
def test_a_command_leaves_the_kasauti_logger_as_it_found_it(args: list[str], code: int) -> None:
    before = _state()

    result = CliRunner().invoke(app, args)

    assert result.exit_code == code, result.stderr
    assert _state() == before


def test_a_verbose_command_still_logs_debug_while_it_runs(tmp_path: Path) -> None:
    result = CliRunner().invoke(app, ["-v", "gate", "--comparison", str(tmp_path / "x.json")])

    assert result.exit_code == 2
    assert "kasauti: DEBUG" in result.stderr  # -v took effect while the command ran
    after = CliRunner().invoke(app, ["gate", "--comparison", str(tmp_path / "x.json")])
    assert "DEBUG" not in after.stderr  # and did not outlive it

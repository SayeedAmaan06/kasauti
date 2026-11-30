"""Decision records: one per call in the plan, each with the four sections."""

from __future__ import annotations

from pathlib import Path

import pytest

DECISIONS = sorted((Path(__file__).resolve().parents[2] / "docs" / "decisions").glob("*.md"))
SECTIONS = ("## Context", "## Decision", "## Alternative", "## Consequences")


def test_thirteen_numbered_records() -> None:
    numbers = [p.name[:4] for p in DECISIONS]
    assert numbers == [f"{i:04d}" for i in range(1, 14)]


@pytest.mark.parametrize("path", DECISIONS, ids=lambda p: p.stem)
def test_record_has_every_section(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    assert text.startswith(f"# {path.name[:4]}. ")
    for section in SECTIONS:
        assert f"\n{section}\n" in text, f"{path.name} lacks {section}"

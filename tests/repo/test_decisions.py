"""Decision records: numbered without gaps, each with a status line and the four sections."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
DECISIONS_DIR = ROOT / "docs" / "decisions"
DECISIONS = sorted(DECISIONS_DIR.glob("*.md"))
DEVIATIONS = ROOT / "docs" / "plan-deviations.md"
SECTIONS = ("## Context", "## Decision", "## Alternative", "## Consequences")
STATUS = re.compile(r"^- Status: (accepted|proposed\b.*|superseded by (\d{4})\b.*)$", re.MULTILINE)
SUPERSEDED_BY = re.compile(r"superseded by (\d{4})")
RECORD_LINK = re.compile(r"\]\(decisions/([^)#]+)\)")


def _numbers() -> list[int]:
    return [int(p.name[:4]) for p in DECISIONS]


def test_records_exist_and_are_numbered_without_gaps() -> None:
    numbers = _numbers()
    assert numbers, "docs/decisions holds no records"
    assert numbers == list(range(1, len(numbers) + 1))


@pytest.mark.parametrize("path", DECISIONS, ids=lambda p: p.stem)
def test_record_has_status_and_every_section(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    assert re.fullmatch(r"\d{4}-[a-z0-9-]+\.md", path.name), path.name
    assert text.startswith(f"# {path.name[:4]}. ")
    assert STATUS.search(text), f"{path.name} lacks a valid status line"
    for section in SECTIONS:
        assert f"\n{section}\n" in text, f"{path.name} lacks {section}"


@pytest.mark.parametrize("path", DECISIONS, ids=lambda p: p.stem)
def test_superseded_by_points_at_a_later_existing_record(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    existing = set(_numbers())
    own = int(path.name[:4])
    for target in SUPERSEDED_BY.findall(text):
        assert int(target) in existing, f"{path.name} is superseded by missing record {target}"
        assert int(target) > own, f"{path.name} is superseded by an earlier record {target}"


def test_plan_deviations_link_only_existing_records() -> None:
    text = DEVIATIONS.read_text(encoding="utf-8")
    links = RECORD_LINK.findall(text)
    assert links, "docs/plan-deviations.md links no decision record"
    names = {p.name for p in DECISIONS}
    missing = sorted(set(links) - names)
    assert not missing, f"docs/plan-deviations.md links missing records: {missing}"

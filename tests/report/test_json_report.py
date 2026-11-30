"""Tests for the machine-readable report."""

from __future__ import annotations

import json
import math
import os
from pathlib import Path

from kasauti.models import Comparison, MetricDelta, Verdict
from kasauti.report.json_report import render_json

GOLDEN = Path(__file__).resolve().parent / "golden"


def test_json_golden_for_each_story(story) -> None:
    text = render_json(story.cmp, story.verdict, story.manifests)
    path = GOLDEN / f"{story.name}.json"
    if os.environ.get("KASAUTI_UPDATE_GOLDEN") == "1":
        path.write_text(text, encoding="utf-8", newline="\n")
    with path.open(encoding="utf-8", newline="") as handle:
        assert text == handle.read()


def test_json_has_sorted_keys_and_round_trips(fail_story) -> None:
    s = fail_story
    text = render_json(s.cmp, s.verdict, s.manifests)
    data = json.loads(text)
    assert list(data) == sorted(data)
    assert data["verdict"]["status"] == "fail"
    assert data["verdict"]["exit_code"] == 1
    assert data["comparison"]["deltas"][0]["flipped_to_fail"][0] == "t011"
    assert data["manifests"]["head"]["git_sha"] == "1" * 40
    assert json.dumps(data, sort_keys=True, indent=2, ensure_ascii=False) + "\n" == text


def test_non_finite_numbers_become_null(fail_story) -> None:
    delta = MetricDelta(
        metric="m",
        kind="graded",
        base=math.nan,
        head=1.0,
        delta=math.inf,
        low=-math.inf,
        high=0.0,
        p_worse=0.5,
        n=1,
    )
    s = fail_story
    text = render_json(
        Comparison(deltas=[delta]), Verdict(status="pass", reasons=[], exit_code=0), s.manifests
    )
    row = json.loads(text)["comparison"]["deltas"][0]
    assert row["base"] is None
    assert row["delta"] is None
    assert row["low"] is None

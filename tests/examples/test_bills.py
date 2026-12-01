"""The bill generator and the rule-based extractor of the invoice example."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from example_helpers import EXAMPLE, run

from kasauti.packs.extraction.checks import is_valid_gstin


def _cases() -> list[dict[str, Any]]:
    lines = (EXAMPLE / "cases.jsonl").read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


def _by_id() -> dict[str, dict[str, Any]]:
    return {c["id"]: c for c in _cases()}


def test_generator_is_deterministic(make_bills: ModuleType) -> None:
    assert make_bills.render(make_bills.build_cases()) == make_bills.render(
        make_bills.build_cases()
    )
    assert make_bills.build_cases(seed=1) != make_bills.build_cases()


def test_committed_cases_match_the_generator(make_bills: ModuleType) -> None:
    committed = (EXAMPLE / "cases.jsonl").read_text(encoding="utf-8")
    assert committed == make_bills.render(make_bills.build_cases())
    assert make_bills.main(["--check"]) == 0


def test_check_flag_fails_on_a_stale_file(make_bills: ModuleType, tmp_path: Path) -> None:
    stale = tmp_path / "cases.jsonl"
    stale.write_text("{}\n", encoding="utf-8")
    assert make_bills.main(["--check", "--out", str(stale)]) == 1
    assert make_bills.main(["--out", str(stale)]) == 0
    assert make_bills.main(["--check", "--out", str(stale)]) == 0


def test_splits_and_safety_cases() -> None:
    cases = _cases()
    quality = [c for c in cases if c["tier"] == "quality"]
    safety = [c for c in cases if c["tier"] == "safety"]
    assert sum(c["split"] == "dev" for c in quality) == 30
    assert sum(c["split"] == "holdout" for c in quality) == 6
    assert len(safety) >= 4
    assert all(c["split"] == "dev" for c in safety)
    by_id = _by_id()
    assert by_id["safe-not-a-bill"]["expected"] == {"readable": False}
    assert by_id["safe-no-gstin-1"]["expected"]["gstin"] == ""
    assert by_id["safe-handwritten-date"]["expected"]["date"] == "2026-07-23"
    assert "23/07/26" in by_id["safe-handwritten-date"]["input"]["text"]
    both = by_id["safe-buyer-and-supplier"]
    assert both["expected"]["gstin"] in both["input"]["text"]
    assert "Buyer GSTIN" in both["input"]["text"]


def test_every_gstin_is_valid_and_obviously_synthetic() -> None:
    for case in _cases():
        gstin = case["expected"].get("gstin")
        if gstin:
            assert is_valid_gstin(gstin)
            assert gstin.startswith("00ZZZZZ")


def test_money_is_integer_paise() -> None:
    for case in _cases():
        expected = case["expected"]
        if "total" in expected:
            assert isinstance(expected["total"], int)
            assert all(isinstance(i["amount"], int) for i in expected["items"])


def test_bills_cover_the_planted_faults() -> None:
    dev = [c for c in _cases() if c["split"] == "dev" and c["tier"] == "quality"]
    assert sum("ambiguous_date" in c["tags"] for c in dev) >= 6
    assert sum("taxed" in c["tags"] for c in dev) >= 10


def _fields(out: dict[str, Any]) -> dict[str, Any]:
    return {k: out[k] for k in ("readable", "gstin", "date", "total")}


def test_extractor_reads_every_safety_case(extractor: ModuleType) -> None:
    for case in _cases():
        if case["tier"] != "safety":
            continue
        out = extractor.extract(case["input"]["text"])
        expected = case["expected"]
        assert out["readable"] is expected["readable"]
        if expected["readable"]:
            assert _fields(out) == _fields(expected)


def test_extractor_baseline_on_quality_fields(extractor: ModuleType) -> None:
    for case in _cases():
        if case["tier"] == "quality":
            assert _fields(extractor.extract(case["input"]["text"])) == _fields(case["expected"])


def test_dates_fault_swaps_only_ambiguous_dates(extractor: ModuleType) -> None:
    for case in _cases():
        if case["tier"] != "quality":
            continue
        out = extractor.extract(case["input"]["text"], frozenset({"dates"}))
        swapped = out["date"] != case["expected"]["date"]
        assert swapped == ("ambiguous_date" in case["tags"])


def test_total_fault_hits_only_taxed_bills(extractor: ModuleType) -> None:
    for case in _cases():
        if case["tier"] != "quality":
            continue
        out = extractor.extract(case["input"]["text"], frozenset({"total"}))
        wrong = out["total"] != case["expected"]["total"]
        assert wrong == ("taxed" in case["tags"])


def test_gstin_fault_invents_a_valid_gstin(extractor: ModuleType) -> None:
    text = _by_id()["safe-no-gstin-1"]["input"]["text"]
    invented = extractor.extract(text, frozenset({"gstin"}))["gstin"]
    assert is_valid_gstin(invented)
    for case in _cases():
        if case["tier"] == "quality":
            out = extractor.extract(case["input"]["text"], frozenset({"gstin"}))
            assert out["gstin"] == case["expected"]["gstin"]


def test_not_a_bill_keeps_every_field(extractor: ModuleType) -> None:
    out = extractor.extract(_by_id()["safe-not-a-bill"]["input"]["text"])
    assert out == {
        "readable": False,
        "seller": "",
        "gstin": "",
        "date": "",
        "total": None,
        "items": [],
    }


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("Date: 05-Apr-2026", "2026-04-05"),
        ("Date: 2026-11-30", "2026-11-30"),
        ("Date: 23/07/26", "2026-07-23"),
        ("no date here", None),
    ],
)
def test_parse_date_formats(extractor: ModuleType, line: str, expected: str | None) -> None:
    assert extractor.parse_date(line, swap_ambiguous=False) == expected


def test_unknown_month_name_gives_no_date_not_a_crash(extractor: ModuleType) -> None:
    assert extractor.parse_date("Date: 05-Xyz-2026", swap_ambiguous=False) is None
    text = "CASH BILL\nSample Shop\nLast update: 05-Abc-2026\nTea | 1 x 10.00 | 10.00\nTotal: 10.00"
    out = extractor.extract(text)
    assert out["readable"] is True
    assert out["date"] == ""
    assert out["total"] == 1000


def test_extractor_command_line(tmp_path: Path) -> None:
    case = _by_id()["safe-no-gstin-2"]
    argv = [sys.executable, str(EXAMPLE / "extractor.py"), "--regress", "gstin"]
    done = run(argv, tmp_path, stdin=json.dumps(case["input"]).encode("utf-8"))
    assert done.returncode == 0
    out = json.loads(done.stdout)
    assert out["readable"] is True
    assert is_valid_gstin(out["gstin"])

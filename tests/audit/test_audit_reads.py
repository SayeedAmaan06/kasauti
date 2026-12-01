"""Which checks read a mutant's path: only checks that apply to the case, and verify it."""

from __future__ import annotations

import json
from pathlib import Path

from audit_helpers import make_check

from kasauti.audit.reads import touches
from kasauti.audit.runner import audit
from kasauti.checks.registry import build_check
from kasauti.config import load_config
from kasauti.loader import load_cases
from kasauti.models import Case, CaseOutput

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"


async def _toy_audit() -> tuple[list[Case], object]:
    suite = load_config(FIXTURES / "kasauti.yaml").suites[0]
    cases = load_cases(FIXTURES / suite.cases)
    checks = [build_check(spec) for spec in suite.checks]
    with (FIXTURES / "runs" / "base.json").open(encoding="utf-8") as handle:
        outputs = [CaseOutput.model_validate(o) for o in json.load(handle)["outputs"]]
    return cases, await audit(cases, outputs, checks, seed=0)


async def test_safety_cases_are_not_read_by_a_check_that_does_not_apply() -> None:
    _, report = await _toy_audit()
    safety = [s for s in report.survived if s.case_id in {"s001", "s002"}]
    assert safety, "the toy suite leaves the safety cases' answer unchecked"
    assert all(s.path == "answer" and not s.read for s in safety)


async def test_per_check_denominators_count_only_applicable_readers() -> None:
    cases, report = await _toy_audit()
    by_name = {row.check: row for row in report.by_check}
    safety_mutants = sum(1 for s in report.survived if s.case_id in {"s001", "s002"})
    # equals applies to the quality cases only, so the safety mutants are not in its count.
    assert by_name["equals"].touching == report.killed + len(report.survived) - safety_mutants
    assert all(c.tier == "safety" for c in cases if c.id in {"s001", "s002"})
    assert by_name["must_not_claim"].touching == 0
    assert by_name["must_not_claim"].kill_rate is None


def test_fieldless_negative_check_reads_no_path_but_a_fielded_one_does() -> None:
    scan = make_check(check="must_not_claim", patterns=["x"], metric="leak")
    notes = make_check(check="must_not_claim", field="notes", patterns=["x"], metric="leak")
    assert not touches(scan, "answer")
    assert touches(notes, "notes")
    assert touches(make_check(check="equals", field="answer", metric="a"), "answer")

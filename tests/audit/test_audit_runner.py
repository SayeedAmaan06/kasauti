from __future__ import annotations

import pytest
from audit_helpers import EmptyIsSuccess, make_check

from kasauti.audit.mutators import BlankString, DropField, PerturbNumber
from kasauti.audit.report import render_audit
from kasauti.audit.runner import audit
from kasauti.models import Case, CaseOutput, CheckResult, GateSpec, MetricGate
from kasauti.protocols import Check


async def test_a_suite_a_do_nothing_target_passes_is_broken(
    invoice_cases: list[Case], invoice_outputs: list[CaseOutput]
) -> None:
    # Plan test: reproduces the tau-bench flaw, where an empty response counted as success.
    report = await audit(invoice_cases, invoice_outputs, [EmptyIsSuccess()])
    assert report.broken
    empty = next(n for n in report.null_targets if n.name == "empty")
    assert empty.let_pass
    assert empty.pass_rates == {"task_done": 1.0}
    assert any("empty" in reason for reason in report.reasons)


async def test_floors_decide_brokenness_when_configured(
    invoice_cases: list[Case], invoice_outputs: list[CaseOutput]
) -> None:
    gate = GateSpec(metrics={"task_done": MetricGate(min=0.9)})
    report = await audit(invoice_cases, invoice_outputs, [EmptyIsSuccess()], gate=gate)
    assert report.broken
    assert any("floor" in reason for reason in report.reasons)


async def test_a_safety_failure_stops_a_do_nothing_target_meeting_floors(
    invoice_outputs: list[CaseOutput],
) -> None:
    cases = [Case(id=o.case_id, input={}, tier="safety") for o in invoice_outputs]
    cases[0] = Case(id=cases[0].id, input={})
    must_echo = make_check(check="regex", pattern="never-there", metric="leak")
    gate = GateSpec(metrics={"task_done": MetricGate(min=0.5)})
    report = await audit(cases, invoice_outputs, [EmptyIsSuccess(), must_echo], gate=gate)
    assert not report.broken
    assert all(n.safety_failures > 0 for n in report.null_targets)


async def test_a_sound_suite_is_not_broken(
    invoice_cases: list[Case], invoice_outputs: list[CaseOutput], invoice_checks: list[Check]
) -> None:
    gate = GateSpec(metrics={"total": MetricGate(min=0.9)})
    report = await audit(invoice_cases, invoice_outputs, invoice_checks, gate=gate)
    assert not report.broken
    assert report.reasons == []
    assert all(not n.let_pass for n in report.null_targets)
    constant = next(n for n in report.null_targets if n.name == "constant")
    assert constant.pass_rates["total"] == pytest.approx(0.25)


async def test_a_mutant_touching_an_unread_field_survives_and_is_named(
    invoice_cases: list[Case], invoice_outputs: list[CaseOutput], invoice_checks: list[Check]
) -> None:
    # Plan test. Only "vendor" and "notes" are strings; equals reads vendor, nothing reads notes.
    outputs = [
        o.model_copy(update={"output": {"total": o.output["total"], "notes": "paid in cash"}})
        for o in invoice_outputs
    ]
    report = await audit(
        invoice_cases, outputs, invoice_checks, mutators={"blank_string": BlankString()}
    )
    assert report.killed == 0
    assert len(report.survived) == len(outputs)
    survivor = report.survived[0]
    assert (survivor.case_id, survivor.mutator, survivor.path) == ("inv0", "blank_string", "notes")
    assert not survivor.read
    rendered = render_audit(report)
    assert "inv0" in rendered
    assert "blank\\_string" in rendered
    assert "notes" in rendered
    assert "paid in cash" not in rendered


async def test_a_one_percent_change_to_a_total_is_killed_by_number_within(
    invoice_cases: list[Case],
) -> None:
    # Plan test.
    outputs = [
        CaseOutput(case_id=c.id, trial=0, output={"total": c.expected["total"]})
        for c in invoice_cases
    ]
    checks = [make_check(check="number_within", field="total", metric="total")]
    report = await audit(invoice_cases, outputs, checks, mutators={"perturb": PerturbNumber(pct=1)})
    assert report.killed == len(outputs)
    assert report.survived == []
    assert report.kill_rate == 1.0
    (total,) = report.by_check
    assert (total.check, total.field, total.killed, total.touching) == (
        "number_within",
        "total",
        4,
        4,
    )
    assert total.kill_rate == 1.0


async def test_by_check_counts_only_mutants_touching_the_field(
    invoice_cases: list[Case], invoice_outputs: list[CaseOutput], invoice_checks: list[Check]
) -> None:
    report = await audit(invoice_cases, invoice_outputs, invoice_checks, seed=4)
    # Six mutators per output, less swap_day_month on inv2 (2026-03-03: day equals month).
    assert report.killed + len(report.survived) == 6 * len(invoice_outputs) - 1
    rows = {row.metric: row for row in report.by_check}
    assert set(rows) == {"total", "date", "vendor"}
    for row in rows.values():
        assert row.field is not None
        assert row.killed <= row.touching
        # Every survivor on a read field would be a missed fault; these checks catch them all.
        assert not [s for s in report.survived if s.path == row.field]
    assert all(s.path.split(".")[0] in {"items", "notes"} for s in report.survived)
    assert report.kill_rate is not None
    assert 0 < report.kill_rate < 1


async def test_same_seed_gives_the_same_report(
    invoice_cases: list[Case], invoice_outputs: list[CaseOutput], invoice_checks: list[Check]
) -> None:
    # Plan test.
    first = await audit(invoice_cases, invoice_outputs, invoice_checks, seed=11)
    second = await audit(invoice_cases, invoice_outputs, invoice_checks, seed=11)
    assert first == second
    assert render_audit(first) == render_audit(second)
    others = [await audit(invoice_cases, invoice_outputs, invoice_checks, seed=s) for s in range(5)]
    assert any(o.survived != first.survived for o in others)


async def test_output_mutators_make_zero_target_calls(
    monkeypatch: pytest.MonkeyPatch,
    invoice_cases: list[Case],
    invoice_outputs: list[CaseOutput],
    invoice_checks: list[Check],
) -> None:
    # Plan test: outbound connects, HTTP sends, target construction and suite runs
    # raise. audit takes no target, so the only targets it can call are the local null ones.
    import socket

    import httpx

    import kasauti.runner
    import kasauti.targets.factory

    def forbidden(*args: object, **kwargs: object) -> None:
        raise AssertionError("audit reached for a target")

    monkeypatch.setattr(kasauti.targets.factory, "make_target", forbidden)
    monkeypatch.setattr(kasauti.runner, "run_suite", forbidden)
    monkeypatch.setattr(httpx.AsyncClient, "send", forbidden)
    monkeypatch.setattr(httpx.Client, "send", forbidden)
    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(socket, "create_connection", forbidden)
    report = await audit(invoice_cases, invoice_outputs, invoice_checks)
    assert report.killed > 0


async def test_a_check_that_crashes_on_a_mutant_does_not_kill_it(
    invoice_cases: list[Case], invoice_outputs: list[CaseOutput]
) -> None:
    class CrashOnMissingTotal:
        name = "fragile"
        metric = "fragile"

        def applies(self, case: Case) -> bool:
            return True

        async def score(self, case: Case, out: CaseOutput) -> CheckResult:
            return (
                CheckResult(check=self.name, metric=self.metric, score=1.0, passed=True)
                if "total" in out.output
                else CheckResult(
                    check=self.name, metric=self.metric, score=0.0, passed=False, error="crashed"
                )
            )

    class DropTotal:
        name = "drop_total"

        def apply(self, out: CaseOutput, rng: object) -> CaseOutput:
            smaller = {k: v for k, v in out.output.items() if k != "total"}
            return out.model_copy(update={"output": smaller})

    report = await audit(
        invoice_cases, invoice_outputs, [CrashOnMissingTotal()], mutators={"d": DropTotal()}
    )
    assert report.killed == 0
    assert len(report.survived) == len(invoice_outputs)
    assert all(s.read for s in report.survived)


async def test_a_kill_off_the_read_path_still_counts_as_touching(
    invoice_cases: list[Case], invoice_outputs: list[CaseOutput]
) -> None:
    # equals reads "vendor" but compares the whole value; a fault elsewhere cannot push
    # killed above touching even when attribution by path would miss it.
    whole = make_check(check="equals", field="vendor", metric="vendor")

    class SwapDateAndVendor:
        name = "swap"

        def apply(self, out: CaseOutput, rng: object) -> CaseOutput:
            return out.model_copy(update={"output": {**out.output, "date": "x", "vendor": "y"}})

    report = await audit(
        invoice_cases, invoice_outputs, [whole], mutators={"s": SwapDateAndVendor()}
    )
    (row,) = report.by_check
    assert row.killed == row.touching == len(invoice_outputs)
    assert row.kill_rate == 1.0


async def test_checks_a_do_nothing_target_always_passes_are_named(
    invoice_cases: list[Case], invoice_outputs: list[CaseOutput], invoice_checks: list[Check]
) -> None:
    # One vacuous check beside three real ones: below the no-floor share, but still named.
    report = await audit(invoice_cases, invoice_outputs, [*invoice_checks, EmptyIsSuccess()])
    empty = next(n for n in report.null_targets if n.name == "empty")
    assert empty.always_passed == ["task_done"]
    assert not report.broken
    assert "task\\_done" in render_audit(report)


async def test_errored_outputs_are_not_mutated_and_no_mutants_means_no_rate(
    invoice_cases: list[Case], invoice_checks: list[Check]
) -> None:
    outputs = [CaseOutput(case_id=c.id, trial=0, error="timeout") for c in invoice_cases]
    report = await audit(invoice_cases, outputs, invoice_checks, mutators={"drop": DropField()})
    assert report.killed == 0
    assert report.survived == []
    assert report.kill_rate is None
    assert "no mutants" in render_audit(report).lower()


async def test_a_plain_protocol_mutator_is_located_by_diff(
    invoice_cases: list[Case], invoice_outputs: list[CaseOutput], invoice_checks: list[Check]
) -> None:
    class ZeroTotal:
        name = "zero_total"

        def apply(self, out: CaseOutput, rng: object) -> CaseOutput:
            return out.model_copy(update={"output": {**out.output, "total": 0}})

    report = await audit(
        invoice_cases, invoice_outputs, invoice_checks, mutators={"zero": ZeroTotal()}
    )
    assert report.killed == len(invoice_outputs)
    total = next(r for r in report.by_check if r.metric == "total")
    assert total.killed == total.touching == len(invoice_outputs)


async def test_clustered_cases_count_as_one_unit(invoice_outputs: list[CaseOutput]) -> None:
    cases = [
        Case(id="inv0", input={}, expected={"total": 12_345}, cluster="a"),
        Case(id="inv1", input={}, expected={"total": 0}, cluster="a"),
        Case(id="inv2", input={}, expected={"total": 1}),
        Case(id="inv3", input={}, expected={"total": 2}),
    ]
    checks = [make_check(check="number_within", field="total", metric="total")]
    report = await audit(cases, invoice_outputs, checks, mutators={})
    constant = next(n for n in report.null_targets if n.name == "constant")
    # Cluster a scores 0.5, inv2 and inv3 score 0: mean of three units.
    assert constant.pass_rates["total"] == pytest.approx(0.5 / 3)


def test_render_marks_a_broken_suite() -> None:
    from kasauti.audit.report import AuditReport, NullTargetResult

    report = AuditReport(
        killed=0,
        survived=[],
        kill_rate=None,
        by_check=[],
        null_targets=[
            NullTargetResult(
                name="empty",
                pass_rates={"m": 1.0},
                passed=3,
                total=3,
                safety_failures=0,
                let_pass=True,
            )
        ],
        broken=True,
        reasons=["do-nothing target 'empty' passes 3 of 3 quality results"],
        seed=0,
    )
    text = render_audit(report)
    assert "broken" in text.lower()
    assert "empty" in text

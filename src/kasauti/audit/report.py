"""The audit report and its markdown rendering.

Nothing here carries a case input or an output value: survivors are named by
case id, mutator and the dotted path the fault was planted at. A path is made of
the output's own keys, so an output keyed by data (``{"<name>": ...}``) shows
those keys; values never appear.
"""

from __future__ import annotations

from pydantic import Field

from kasauti.models import Model
from kasauti.report.escape import escape_text

# Survivor rows rendered before the rest are summarised, to keep the summary readable.
MAX_SURVIVOR_ROWS = 100
BROKEN_RULE = (
    "A suite is broken when a do-nothing target meets every gated min floor with no "
    "safety failure, or, with no floors set, passes more than half of all quality results."
)


class Survivor(Model):
    """A planted fault no check noticed.

    ``read`` is True when some check that applies to the case reads the faulted
    path (a weak check), False when none does (a coverage gap).
    """

    case_id: str
    trial: int
    mutator: str
    path: str
    read: bool


class CheckKill(Model):
    """How well one check catches planted faults.

    ``touching`` counts mutants on cases the check applies to whose fault lies on,
    under or above the field it reads (a check with no field reads the whole
    output). ``kill_rate`` is ``killed / touching``, ``None`` when nothing touched it.
    """

    check: str
    metric: str
    field: str | None
    killed: int
    touching: int
    kill_rate: float | None


class NullTargetResult(Model):
    """How a do-nothing target scored.

    ``pass_rates`` is the quality metric level per metric. ``always_passed`` names
    the quality metrics whose every scored result this target passed: a check
    that cannot tell a do-nothing answer from a real one.
    """

    name: str
    pass_rates: dict[str, float]
    passed: int
    total: int
    safety_failures: int
    let_pass: bool
    always_passed: list[str] = Field(default_factory=list)


class AuditReport(Model):
    """The audit of one suite. ``kill_rate`` is ``None`` when no mutant could be made."""

    killed: int
    survived: list[Survivor]
    kill_rate: float | None
    by_check: list[CheckKill]
    null_targets: list[NullTargetResult]
    broken: bool
    reasons: list[str]
    seed: int


def _rate(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.0%}"


def _null_section(report: AuditReport) -> list[str]:
    lines = [
        "## Do-nothing targets",
        "",
        "| Target | Metric levels | Safety failures | Let through |",
        "| --- | --- | --- | --- |",
    ]
    for null in report.null_targets:
        levels = ", ".join(f"{escape_text(m)} {v:.2f}" for m, v in sorted(null.pass_rates.items()))
        verdict = "**yes**" if null.let_pass else "no"
        name = escape_text(null.name)
        lines.append(f"| {name} | {levels or 'none'} | {null.safety_failures} | {verdict} |")
    vacuous = sorted({m for null in report.null_targets for m in null.always_passed})
    if vacuous:
        names = ", ".join(escape_text(m) for m in vacuous)
        lines += ["", f"A do-nothing target passes every result of: {names}."]
    return lines


def _mutant_section(report: AuditReport) -> list[str]:
    total = report.killed + len(report.survived)
    lines = ["## Planted faults", ""]
    if total == 0:
        return [*lines, "No mutants could be planted in the recorded outputs."]
    lines.append(f"Killed {report.killed} of {total} mutants ({_rate(report.kill_rate)}).")
    if report.by_check:
        lines += [
            "",
            "| Check | Metric | Field | Killed | Touching | Kill rate |",
            "| --- | --- | --- | --- | --- | --- |",
        ]
        for row in report.by_check:
            field = escape_text(row.field) if row.field is not None else "(whole output)"
            lines.append(
                f"| {escape_text(row.check)} | {escape_text(row.metric)} | {field} "
                f"| {row.killed} | {row.touching} | {_rate(row.kill_rate)} |"
            )
    return lines


def _survivor_section(report: AuditReport) -> list[str]:
    if not report.survived:
        return []
    lines = [
        "## Survivors",
        "",
        "| Case | Trial | Mutator | Path | Read by a check |",
        "| --- | --- | --- | --- | --- |",
    ]
    for s in report.survived[:MAX_SURVIVOR_ROWS]:
        lines.append(
            f"| {escape_text(s.case_id)} | {s.trial} | {escape_text(s.mutator)} "
            f"| {escape_text(s.path)} | {'yes' if s.read else 'no'} |"
        )
    hidden = len(report.survived) - MAX_SURVIVOR_ROWS
    if hidden > 0:
        lines += ["", f"And {hidden} more survivor(s) not shown."]
    return lines


def render_audit(report: AuditReport) -> str:
    """A markdown summary of the audit, naming survivors by case id, mutator and path."""
    verdict = "broken" if report.broken else "sound"
    lines = ["# Kasauti suite audit", "", f"**Suite: {verdict}** (seed {report.seed})", ""]
    lines += [BROKEN_RULE, ""]
    lines += [f"- {escape_text(reason, max_len=400)}" for reason in report.reasons]
    if report.reasons:
        lines.append("")
    sections = [_null_section(report), _mutant_section(report), _survivor_section(report)]
    for section in sections:
        if section:
            lines += [*section, ""]
    return "\n".join(lines).rstrip() + "\n"

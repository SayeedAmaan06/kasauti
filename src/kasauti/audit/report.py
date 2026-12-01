"""The audit report and its markdown rendering.

Nothing here carries a case input or an output value: survivors are named by
case id, mutator and the dotted path the fault was planted at. A path is made of
the output's own keys, so an output keyed by data (``{"<name>": ...}``) shows
those keys; values never appear.
"""

from __future__ import annotations

from dataclasses import dataclass

from pydantic import Field

from kasauti.models import Model
from kasauti.report.escape import MAX_TEXT, escape_text, plain_text

# Survivor rows rendered before the rest are summarised, to keep the summary readable.
MAX_SURVIVOR_ROWS = 100
BROKEN_RULE = (
    "A suite is broken when a do-nothing target meets every gated min floor with no "
    "safety failure, or, with no floors set, passes more than half of the quality results "
    "of the checks that fail on an empty output (all of them, if every check passes on one)."
)
LISTS_NOTE = (
    "Two lists below are not verdicts. *Passes every result* names metrics a do-nothing "
    "target never failed: a check that cannot tell a do-nothing answer from a real one. "
    "*Passes on empty output* names checks that passed on the empty target for every case; "
    "a negative check (such as `must_not_claim` on an absent field) rightly does, so these "
    "are left out of the no-floor rule."
)
KILL_RATE_NOTE = (
    "The total kill rate mixes coverage with strength: a fault on a field no check reads "
    "counts against it as much as a weak check does. Read the per check table (`by_check`) "
    "for how well each check catches faults on what it reads."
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
    output, except a negative check such as ``must_not_claim``, which only scans for
    forbidden text and counts a mutant only when it kills it). ``kill_rate`` is
    ``killed / touching``, ``None`` when nothing touched it.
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
    that cannot tell a do-nothing answer from a real one. ``passed`` of ``total`` are
    the quality results the no-floor rule counts: checks that pass on an empty output
    are left out unless every check does.
    """

    name: str
    pass_rates: dict[str, float]
    passed: int
    total: int
    safety_failures: int
    let_pass: bool
    always_passed: list[str] = Field(default_factory=list)


class AuditReport(Model):
    """The audit of one suite. ``kill_rate`` is ``None`` when no mutant could be made.

    ``kill_rate`` is over every mutant planted on an output where some result passed; it
    mixes coverage with strength, so ``by_check`` is the figure to read.
    """

    killed: int
    survived: list[Survivor]
    kill_rate: float | None
    by_check: list[CheckKill]
    null_targets: list[NullTargetResult]
    broken: bool
    reasons: list[str]
    seed: int
    # Quality checks, as "<check> (<metric>)", that passed on the empty target for every
    # case; they are left out of the no-floor broken rule.
    passes_on_empty: list[str] = Field(default_factory=list)
    # Mutants that would sit on an output where no result passed (no kill is possible),
    # left out of the kill-rate denominator.
    skipped_unkillable: int = 0


@dataclass(frozen=True)
class _Style:
    """How one output format writes text, emphasis, headings and tables."""

    markdown: bool

    def esc(self, text: str, max_len: int = MAX_TEXT) -> str:
        return escape_text(text, max_len) if self.markdown else plain_text(text, max_len)

    def prose(self, text: str) -> str:
        """Fixed prose: markdown keeps its markup, plain text drops it."""
        return text if self.markdown else text.replace("`", "").replace("*", "")

    def heading(self, level: int, text: str) -> str:
        return f"{'#' * level} {text}" if self.markdown else text.upper()

    def strong(self, text: str) -> str:
        return f"**{text}**" if self.markdown else text.upper()

    def table(self, header: list[str], rows: list[list[str]]) -> list[str]:
        if self.markdown:
            lines = ["| " + " | ".join(header) + " |", "|" + " --- |" * len(header)]
            return lines + ["| " + " | ".join(row) + " |" for row in rows]
        widths = [max(len(c) for c in col) for col in zip(header, *rows, strict=True)]
        return [
            "  ".join(c.ljust(w) for c, w in zip(row, widths, strict=True)).rstrip()
            for row in [header, *rows]
        ]


MARKDOWN = _Style(markdown=True)
PLAIN = _Style(markdown=False)


def _rate(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.0%}"


def _null_section(report: AuditReport, st: _Style) -> list[str]:
    rows = []
    for null in report.null_targets:
        levels = ", ".join(f"{st.esc(m)} {v:.2f}" for m, v in sorted(null.pass_rates.items()))
        verdict = st.strong("yes") if null.let_pass else "no"
        rows.append([st.esc(null.name), levels or "none", str(null.safety_failures), verdict])
    header = ["Target", "Metric levels", "Safety failures", "Let through"]
    lines = [st.heading(2, "Do-nothing targets"), "", *st.table(header, rows)]
    lines += ["", st.prose(LISTS_NOTE)]
    vacuous = sorted({m for null in report.null_targets for m in null.always_passed})
    if vacuous:
        names = ", ".join(st.esc(m) for m in vacuous)
        lines += ["", f"Passes every result (a do-nothing target, metric): {names}."]
    if report.passes_on_empty:
        names = ", ".join(st.esc(c) for c in report.passes_on_empty)
        lines += ["", f"Passes on empty output (check): {names}."]
    return lines


def _mutant_section(report: AuditReport, st: _Style) -> list[str]:
    total = report.killed + len(report.survived)
    lines = [st.heading(2, "Planted faults"), ""]
    if report.skipped_unkillable:
        lines += [
            f"{report.skipped_unkillable} mutant(s) on outputs where no check result passed "
            "were skipped: nothing there can catch a fault, so they are not counted.",
            "",
        ]
    if total == 0:
        return [*lines, "No mutants could be planted in the recorded outputs."]
    lines.append(
        f"Killed {report.killed} of {total} mutants ({_rate(report.kill_rate)}), counting a "
        "mutant as killed when any one check caught it."
    )
    lines += ["", st.prose(KILL_RATE_NOTE)]
    if report.by_check:
        rows = [
            [
                st.esc(row.check),
                st.esc(row.metric),
                st.esc(row.field) if row.field is not None else "(whole output)",
                str(row.killed),
                str(row.touching),
                _rate(row.kill_rate),
            ]
            for row in report.by_check
        ]
        header = ["Check", "Metric", "Field", "Killed", "Touching", "Kill rate"]
        lines += ["", *st.table(header, rows)]
    return lines


def _survivor_section(report: AuditReport, st: _Style) -> list[str]:
    if not report.survived:
        return []
    rows = [
        [
            st.esc(s.case_id),
            str(s.trial),
            st.esc(s.mutator),
            st.esc(s.path),
            "yes" if s.read else "no",
        ]
        for s in report.survived[:MAX_SURVIVOR_ROWS]
    ]
    header = ["Case", "Trial", "Mutator", "Path", "Read by a check"]
    lines = [st.heading(2, "Survivors"), "", *st.table(header, rows)]
    hidden = len(report.survived) - MAX_SURVIVOR_ROWS
    if hidden > 0:
        lines += ["", f"And {hidden} more survivor(s) not shown."]
    return lines


def _render(report: AuditReport, st: _Style) -> str:
    verdict = "broken" if report.broken else "sound"
    lines = [st.heading(1, "Kasauti suite audit"), ""]
    lines += [f"{st.strong(f'Suite: {verdict}')} (seed {report.seed})", ""]
    lines += [BROKEN_RULE, ""]
    lines += [f"- {st.esc(reason, max_len=400)}" for reason in report.reasons]
    if report.reasons:
        lines.append("")
    sections = [_null_section(report, st), _mutant_section(report, st)]
    for section in [*sections, _survivor_section(report, st)]:
        if section:
            lines += [*section, ""]
    return "\n".join(lines).rstrip() + "\n"


def render_audit(report: AuditReport) -> str:
    """A markdown summary of the audit, naming survivors by case id, mutator and path."""
    return _render(report, MARKDOWN)


def render_audit_text(report: AuditReport) -> str:
    """The same summary as plain text for a terminal: no markdown, no HTML escapes.

    Suite strings go through ``kasauti.report.escape.plain_text``.
    """
    return _render(report, PLAIN)

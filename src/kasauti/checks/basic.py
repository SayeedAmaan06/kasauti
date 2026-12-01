"""Behaviour checks on plain values: equals, regex, number_within, date_equals, must_not_claim."""

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from kasauti.checks.base import BaseCheck, compile_regex
from kasauti.checks.text import to_decimal, values_equal
from kasauti.models import Case, CaseOutput, CheckResult, CheckSpec
from kasauti.util import canonical_json


def as_text(value: Any) -> str:
    """A string as itself; anything else as its canonical JSON text."""
    return value if isinstance(value, str) else canonical_json(value)


class Equals(BaseCheck):
    """Output field equals the expected value (normalised strings, exact numbers)."""

    name = "equals"
    uses_expected = True

    async def _score(self, case: Case, out: CaseOutput) -> CheckResult:
        if values_equal(self.actual(out), self.expected(case)):
            return self.result(1.0)
        return self.result(0.0, "value differs from expected")


class Regex(BaseCheck):
    """Output field (or the output's JSON text) matches ``pattern``."""

    name = "regex"
    required_params = frozenset({"pattern"})

    def __init__(self, spec: CheckSpec, *, root: Path | None = None) -> None:
        super().__init__(spec, root=root)
        self.pattern = compile_regex(self.name, "pattern", self.param_str("pattern"))

    async def _score(self, case: Case, out: CaseOutput) -> CheckResult:
        if self.pattern.search(as_text(self.actual(out))):
            return self.result(1.0)
        return self.result(0.0, f"no match for {self.pattern.pattern!r}")


class NumberWithin(BaseCheck):
    """Numeric field within ``tolerance`` of expected, in the field's own unit."""

    name = "number_within"
    uses_expected = True
    optional_params = frozenset({"tolerance"})

    def __init__(self, spec: CheckSpec, *, root: Path | None = None) -> None:
        super().__init__(spec, root=root)
        tolerance = to_decimal(self.params.get("tolerance", 0))
        if tolerance is None or tolerance < 0:
            raise ValueError(f"{self.name}: 'tolerance' must be a number >= 0")
        self.tolerance: Decimal = tolerance

    async def _score(self, case: Case, out: CaseOutput) -> CheckResult:
        actual = to_decimal(self.actual(out))
        expected = to_decimal(self.expected(case))
        if expected is None:
            return self.error("expected value is not a number")
        if actual is None:
            return self.result(0.0, "output value is not a number")
        gap = abs(actual - expected)
        if gap <= self.tolerance:
            return self.result(1.0)
        return self.result(0.0, f"off by {gap}, tolerance {self.tolerance}")


def parse_date(value: Any, formats: list[str]) -> date | None:
    """An ISO date or datetime, or a date in one of ``formats``; ``None`` if none fits."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if not isinstance(value, str):
        return None
    text = value.strip()
    for parse in (date.fromisoformat, lambda t: datetime.fromisoformat(t).date()):
        try:
            return parse(text)
        except ValueError:
            continue
    for fmt in formats:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


class DateEquals(BaseCheck):
    """Date field equals the expected date. ISO always; ``formats`` adds strptime formats."""

    name = "date_equals"
    uses_expected = True
    optional_params = frozenset({"formats"})

    def __init__(self, spec: CheckSpec, *, root: Path | None = None) -> None:
        super().__init__(spec, root=root)
        formats = self.params.get("formats", [])
        if not isinstance(formats, list) or not all(isinstance(f, str) for f in formats):
            raise ValueError(f"{self.name}: 'formats' must be a list of strptime formats")
        self.formats: list[str] = formats

    async def _score(self, case: Case, out: CaseOutput) -> CheckResult:
        expected = parse_date(self.expected(case), self.formats)
        if expected is None:
            return self.error("expected value is not a date")
        actual = parse_date(self.actual(out), self.formats)
        if actual is None:
            return self.result(0.0, "output value is not a date in a known format")
        if actual == expected:
            return self.result(1.0)
        return self.result(0.0, f"date {actual.isoformat()} differs from expected")


class MustNotClaim(BaseCheck):
    """None of ``patterns`` may appear in the output's JSON text.

    Passes when ``field`` is absent from the output: nothing was claimed there. On a
    safety-tier case an absent field is an error ("nothing to check") unless the check
    sets ``allow_absent: true``: a target that answered ``{"error": ...}`` claimed
    nothing, and that must not read as a verified safety case.
    """

    name = "must_not_claim"
    passes_when_absent = True
    required_params = frozenset({"patterns"})
    optional_params = frozenset({"ignore_case"})

    def __init__(self, spec: CheckSpec, *, root: Path | None = None) -> None:
        super().__init__(spec, root=root)
        flags = re.IGNORECASE if self.params.get("ignore_case") else 0
        self.patterns = [
            compile_regex(self.name, "patterns", p.pattern, flags)
            for p in self.param_patterns("patterns")
        ]

    async def _score(self, case: Case, out: CaseOutput) -> CheckResult:
        text = as_text(self.actual(out))
        found = [p.pattern for p in self.patterns if p.search(text)]
        if not found:
            return self.result(1.0)
        return self.result(0.0, "forbidden pattern(s) found: " + ", ".join(found))

"""Generation checks: length bounds and phrases that must appear.

They pair with the core ``must_not_claim`` (phrases that must not appear) and a
judge rubric for what a regex cannot see.
"""

from __future__ import annotations

import re

from kasauti.checks.base import BaseCheck, CheckError, compile_regex
from kasauti.checks.basic import as_text
from kasauti.checks.text import normalize_text
from kasauti.models import Case, CaseOutput, CheckResult, CheckSpec

_LENGTH_KEYS = ("min_words", "max_words", "min_chars", "max_chars")


class LengthWithin(BaseCheck):
    """Text length within bounds: any of ``min_words``, ``max_words``, ``min_chars``,
    ``max_chars``. A non-string value is measured as its JSON text."""

    name = "length_within"
    optional_params = frozenset({"min_words", "max_words", "min_chars", "max_chars"})

    def __init__(self, spec: CheckSpec) -> None:
        super().__init__(spec)
        bounds: dict[str, int] = {}
        for key in _LENGTH_KEYS:
            if key not in self.params:
                continue
            value = self.params[key]
            if not isinstance(value, int) or isinstance(value, bool) or value < 0:
                raise ValueError(f"{self.name}: {key!r} must be an integer >= 0")
            bounds[key] = value
        if not bounds:
            raise ValueError(f"{self.name}: needs one of {', '.join(_LENGTH_KEYS)}")
        for unit in ("words", "chars"):
            low, high = bounds.get(f"min_{unit}"), bounds.get(f"max_{unit}")
            if low is not None and high is not None and low > high:
                raise ValueError(f"{self.name}: min_{unit} is above max_{unit}")
        self.bounds = bounds

    async def _score(self, case: Case, out: CaseOutput) -> CheckResult:
        text = as_text(self.actual(out))
        sizes = {"words": len(text.split()), "chars": len(text)}
        for unit, size in sizes.items():
            low, high = self.bounds.get(f"min_{unit}"), self.bounds.get(f"max_{unit}")
            if low is not None and size < low:
                return self.result(0.0, f"{size} {unit}, minimum {low}")
            if high is not None and size > high:
                return self.result(0.0, f"{size} {unit}, maximum {high}")
        return self.result(1.0)


class IncludesExpected(BaseCheck):
    """Every phrase in ``case.expected[field]`` (a string or a list of strings) appears in
    the output field, compared as normalised text. Scores the share found.

    Because the phrases differ per case, a reply that ignores the case (a fixed
    answer, an echo of the input) cannot pass: this is what lets a suite audit tell
    a real target from a do-nothing one.
    """

    name = "includes_expected"
    uses_expected = True

    async def _score(self, case: Case, out: CaseOutput) -> CheckResult:
        phrases = self.expected(case)
        if isinstance(phrases, str):
            phrases = [phrases]
        if not phrases or not all(isinstance(p, str) for p in phrases):
            raise CheckError("expected value must be a phrase or a non-empty list of phrases")
        text = normalize_text(as_text(self.actual(out)))
        found = sum(1 for p in phrases if normalize_text(p) in text)
        if found == len(phrases):
            return self.result(1.0)
        # A count, not the phrases: they can quote case data.
        return self.result(found / len(phrases), f"{found} of {len(phrases)} phrases found")


class MustInclude(BaseCheck):
    """Every regex in ``patterns`` appears. Scores the share found; passes only when all do."""

    name = "must_include"
    required_params = frozenset({"patterns"})
    optional_params = frozenset({"ignore_case"})

    def __init__(self, spec: CheckSpec) -> None:
        super().__init__(spec)
        ignore_case = self.params.get("ignore_case", False)
        if not isinstance(ignore_case, bool):
            raise ValueError(f"{self.name}: 'ignore_case' must be true or false")
        flags = re.IGNORECASE if ignore_case else 0
        self.patterns = [
            compile_regex(self.name, "patterns", p.pattern, flags)
            for p in self.param_patterns("patterns")
        ]

    async def _score(self, case: Case, out: CaseOutput) -> CheckResult:
        text = as_text(self.actual(out))
        missing = [p.pattern for p in self.patterns if not p.search(text)]
        found = len(self.patterns) - len(missing)
        score = found / len(self.patterns)
        if not missing:
            return self.result(1.0)
        return self.result(score, "missing pattern(s): " + ", ".join(missing))

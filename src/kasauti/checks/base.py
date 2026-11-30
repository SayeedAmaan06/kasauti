"""Shared machinery for the core checks.

Every check is built as ``cls(spec)`` and validates its params there, raising
``ValueError`` on a bad config. ``score`` never raises: a check that breaks
returns a ``CheckResult`` with ``error`` set.
"""

from __future__ import annotations

import logging
import re
from typing import Any, ClassVar

from kasauti.models import Case, CaseOutput, CheckResult, CheckSpec
from kasauti.util import MISSING, get_path

logger = logging.getLogger("kasauti.checks")


class FieldMissing(Exception):
    """The configured field is absent from the output. Scored 0, not an error."""

    def __init__(self, path: str) -> None:
        super().__init__(path)
        self.path = path


class ExpectedMissing(Exception):
    """The configured field is absent from ``case.expected``: a check error."""

    def __init__(self, path: str) -> None:
        super().__init__(path)
        self.path = path


class BaseCheck:
    """Base for the core checks. Subclasses set ``name`` and implement ``_score``."""

    name: str = ""  # the check name; a plain attribute to satisfy the Check protocol
    # True when the check compares against ``case.expected[field]``.
    uses_expected: ClassVar[bool] = False

    def __init__(self, spec: CheckSpec) -> None:
        self.spec = spec
        self.metric = spec.metric_name
        self.params = spec.params

    def applies(self, case: Case) -> bool:
        if self.spec.tags and not set(self.spec.tags) & set(case.tags):
            return False
        if self.uses_expected and self.spec.field is not None and "value" not in self.params:
            return get_path(case.expected, self.spec.field) is not MISSING
        return True

    async def score(self, case: Case, out: CaseOutput) -> CheckResult:
        if out.error is not None:
            return self.error("the output errored; nothing to score")
        try:
            return await self._score(case, out)
        except FieldMissing as missing:
            return self.result(0.0, f"field {missing.path!r} missing from output")
        except ExpectedMissing as missing:
            return self.error(f"field {missing.path!r} missing from the case's expected values")
        except Exception as exc:
            # Exception text may quote case data, so only the type is reported.
            logger.warning("check %s raised %s", self.name, type(exc).__name__)
            return self.error(f"check raised {type(exc).__name__}")

    async def _score(self, case: Case, out: CaseOutput) -> CheckResult:
        raise NotImplementedError

    # ---- helpers for subclasses --------------------------------------------

    def result(self, score: float, detail: str = "", *, passed: bool | None = None) -> CheckResult:
        return CheckResult(
            check=self.name,
            metric=self.metric,
            score=score,
            passed=score >= 1.0 if passed is None else passed,
            detail=detail,
        )

    def error(self, message: str) -> CheckResult:
        return CheckResult(
            check=self.name, metric=self.metric, score=0.0, passed=False, error=message
        )

    def actual(self, out: CaseOutput) -> Any:
        """The output value under ``field``, or the whole output when there is no field."""
        if self.spec.field is None:
            return out.output
        value = get_path(out.output, self.spec.field)
        if value is MISSING:
            raise FieldMissing(self.spec.field)
        return value

    def expected(self, case: Case) -> Any:
        """``params.value`` when given, else ``case.expected[field]`` (or all of it)."""
        if "value" in self.params:
            return self.params["value"]
        if self.spec.field is None:
            return case.expected
        value = get_path(case.expected, self.spec.field)
        if value is MISSING:
            raise ExpectedMissing(self.spec.field)
        return value

    # ---- param readers -------------------------------------------------------

    def param_patterns(self, key: str, *, required: bool = True) -> list[re.Pattern[str]]:
        raw = self.params.get(key, [])
        if isinstance(raw, str):
            raw = [raw]
        if not isinstance(raw, list) or not all(isinstance(p, str) for p in raw):
            raise ValueError(f"{self.name}: {key!r} must be a list of regex strings")
        if required and not raw:
            raise ValueError(f"{self.name}: needs a non-empty {key!r} list")
        return [compile_regex(self.name, key, p) for p in raw]

    def param_str(self, key: str) -> str:
        value = self.params.get(key)
        if not isinstance(value, str) or not value:
            raise ValueError(f"{self.name}: needs a non-empty string {key!r}")
        return value


def compile_regex(check: str, key: str, pattern: str, flags: int = 0) -> re.Pattern[str]:
    try:
        return re.compile(pattern, flags)
    except re.error as exc:
        raise ValueError(f"{check}: {key!r} has an invalid regex: {exc}") from exc

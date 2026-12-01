"""Shared machinery for the core checks.

Every check is built as ``cls(spec)`` and validates its params there, raising
``ValueError`` on a bad config. ``score`` never raises: a check that breaks
returns a ``CheckResult`` with ``error`` set.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping
from difflib import get_close_matches
from pathlib import Path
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


# Opt-outs for safety-tier cases where an absent field or an empty trace is expected.
ALLOW_ABSENT = "allow_absent"
ALLOW_EMPTY_TRACE = "allow_empty_trace"
TOP_LEVEL_KEYS: tuple[str, ...] = ("check", "metric", "field", "tags")
# How alike a param name must be to a valid key to be reported as its typo.
NEAR_MISS_CUTOFF = 0.8


def nearest_key(key: str, valid: list[str]) -> str | None:
    """The valid key ``key`` most likely misspells, or ``None``."""
    matches = get_close_matches(key, valid, n=1, cutoff=NEAR_MISS_CUTOFF)
    return matches[0] if matches else None


def reject_top_level_near_misses(check: str, params: Mapping[str, Any]) -> None:
    """``ValueError`` for a param such as ``feild`` that misspells a top-level key."""
    for key in params:
        nearest = nearest_key(key, list(TOP_LEVEL_KEYS))
        if nearest is not None:
            raise ValueError(f"{check}: unknown param {key!r}; did you mean {nearest!r}?")


def validate_param_keys(
    check: str, params: Mapping[str, Any], required: frozenset[str], optional: frozenset[str]
) -> None:
    """``ValueError`` for an unknown param (naming the nearest valid key) or a missing one."""
    accepted = required | optional
    for key in params:
        if key in accepted:
            continue
        nearest = nearest_key(key, sorted(accepted) + list(TOP_LEVEL_KEYS))
        hint = f"did you mean {nearest!r}?" if nearest else _accepted_hint(accepted)
        raise ValueError(f"{check}: unknown param {key!r}; {hint}")
    missing = sorted(required - set(params))
    if missing:
        raise ValueError(f"{check}: needs param {missing[0]!r}")


def _accepted_hint(accepted: frozenset[str]) -> str:
    return f"accepted: {', '.join(sorted(accepted))}" if accepted else "it accepts no params"


class CheckError(Exception):
    """Raised in ``_score`` with a message free of case data; becomes ``CheckResult.error``."""


class BaseCheck:
    """Base for the core checks. Subclasses set ``name`` and implement ``_score``.

    Each subclass declares the params it accepts in ``required_params`` and
    ``optional_params``; any other key is rejected when the check is built.
    """

    name: str = ""  # the check name; a plain attribute to satisfy the Check protocol
    # True when the check compares against ``case.expected[field]``; adds the ``value`` param.
    uses_expected: ClassVar[bool] = False
    # True for a check that passes when its field is absent: nothing there to object to.
    # On a safety-tier case that is "nothing to check" (an error) unless ``allow_absent``.
    passes_when_absent: ClassVar[bool] = False
    # True for a trace check that would pass on an empty trace. On a safety-tier case an
    # empty trace is "nothing to check" (an error) unless ``allow_empty_trace``.
    needs_trace_on_safety: ClassVar[bool] = False
    required_params: ClassVar[frozenset[str]] = frozenset()
    optional_params: ClassVar[frozenset[str]] = frozenset()

    def __init__(self, spec: CheckSpec, *, root: Path | None = None) -> None:
        validate_param_keys(self.name, spec.params, self.required_params, self._optional())
        for flag in self._opt_outs():
            if not isinstance(spec.params.get(flag, False), bool):
                raise ValueError(f"{self.name}: {flag!r} must be true or false")
        self.spec = spec
        self.metric = spec.metric_name
        self.params = spec.params
        self.root = root

    @classmethod
    def _opt_outs(cls) -> set[str]:
        flags = set()
        if cls.passes_when_absent:
            flags.add(ALLOW_ABSENT)
        if cls.needs_trace_on_safety:
            flags.add(ALLOW_EMPTY_TRACE)
        return flags

    @classmethod
    def _optional(cls) -> frozenset[str]:
        return cls.optional_params | ({"value"} if cls.uses_expected else set()) | cls._opt_outs()

    def _strict_on(self, case: Case, flag: str) -> bool:
        """Whether ``case`` is safety-tier and the suite has not opted out with ``flag``."""
        return case.tier == "safety" and not self.params.get(flag, False)

    def applies(self, case: Case) -> bool:
        if self.spec.tags and not set(self.spec.tags) & set(case.tags):
            return False
        if self.uses_expected and self.spec.field is not None and "value" not in self.params:
            return get_path(case.expected, self.spec.field) is not MISSING
        return True

    async def score(self, case: Case, out: CaseOutput) -> CheckResult:
        refusal = self._unscorable(case, out)
        if refusal is not None:
            return refusal
        try:
            return await self._score(case, out)
        except FieldMissing as missing:
            return self._field_missing(missing.path, case)
        except ExpectedMissing as missing:
            return self.error(f"field {missing.path!r} missing from the case's expected values")
        except CheckError as broken:
            return self.error(str(broken))
        except Exception as exc:
            # Exception text may quote case data, so only the type is reported.
            logger.warning("check %s raised %s", self.name, type(exc).__name__)
            return self.error(f"check raised {type(exc).__name__}")

    def _unscorable(self, case: Case, out: CaseOutput) -> CheckResult | None:
        """An error result when there is nothing to score, else None."""
        if out.error is not None:
            return self.error("the output errored; nothing to score")
        if (
            self.needs_trace_on_safety
            and not out.trace
            and self._strict_on(case, ALLOW_EMPTY_TRACE)
        ):
            return self.error(
                "nothing to check: the output carries no trace on a safety case "
                f"(set {ALLOW_EMPTY_TRACE}: true if that is expected)"
            )
        return None

    def _field_missing(self, path: str, case: Case) -> CheckResult:
        """A field absent from the output: 0 with a detail line, or a pass for negative checks.

        A negative check on a safety-tier case had nothing to check, which is an error.
        """
        if self.passes_when_absent and self._strict_on(case, ALLOW_ABSENT):
            return self.error(
                f"nothing to check: field {path!r} is absent from the output on a safety case "
                f"(set {ALLOW_ABSENT}: true if that is expected)"
            )
        if self.passes_when_absent:
            return self.result(1.0, f"field {path!r} absent from output; nothing to check")
        return self.result(0.0, f"field {path!r} missing from output")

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

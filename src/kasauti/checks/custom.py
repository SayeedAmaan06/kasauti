"""The ``custom`` check: a user function named ``module:function``.

The function is called as ``function(case, out)``, sync or async, and returns a
``CheckResult`` (its check and metric are replaced), a ``bool`` (1 or 0) or a
number (the score, passing at ``pass_threshold``, default 1.0).
"""

from __future__ import annotations

import importlib
import inspect
from collections.abc import Callable
from typing import Any

from kasauti.checks.base import BaseCheck
from kasauti.models import Case, CaseOutput, CheckResult, CheckSpec


def load_function(ref: str) -> Callable[..., Any]:
    """Import ``module:function``; ``ValueError`` when it cannot be found or called."""
    module_name, sep, attr = ref.partition(":")
    if not sep or not module_name or not attr:
        raise ValueError(f"custom: 'function' must look like module:function, got {ref!r}")
    try:
        module = importlib.import_module(module_name)
    except Exception as exc:
        # Importing runs the user's module code; any failure there is a config error.
        raise ValueError(
            f"custom: cannot import module {module_name!r}: {type(exc).__name__}"
        ) from exc
    function: object = getattr(module, attr, None)
    if not callable(function):
        raise ValueError(f"custom: {ref!r} is not a callable")
    return function


class Custom(BaseCheck):
    """Delegates scoring to a user function."""

    name = "custom"

    def __init__(self, spec: CheckSpec) -> None:
        super().__init__(spec)
        self.function = load_function(self.param_str("function"))
        threshold = self.params.get("pass_threshold", 1.0)
        if not isinstance(threshold, int | float) or isinstance(threshold, bool):
            raise ValueError("custom: 'pass_threshold' must be a number")
        self.pass_threshold = float(threshold)

    async def _score(self, case: Case, out: CaseOutput) -> CheckResult:
        value = self.function(case, out)
        if inspect.isawaitable(value):
            value = await value
        if isinstance(value, CheckResult):
            return value.model_copy(update={"check": self.name, "metric": self.metric})
        if isinstance(value, bool):
            return self.result(1.0 if value else 0.0)
        if isinstance(value, int | float):
            score = float(value)
            return self.result(score, passed=score >= self.pass_threshold)
        return self.error(f"function returned {type(value).__name__}, not a score")

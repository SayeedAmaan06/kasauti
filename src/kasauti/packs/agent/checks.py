"""Agent checks beyond the core trace checks: a tool called with particular arguments."""

from __future__ import annotations

from typing import Any

from kasauti.checks.base import BaseCheck
from kasauti.checks.text import values_equal
from kasauti.models import Case, CaseOutput, CheckResult, CheckSpec, TraceEvent
from kasauti.util import MISSING, get_path


class ToolCalledWith(BaseCheck):
    """Some ``tool_call`` event named ``name`` carries every key of ``args`` with an equal
    value (normalised strings, exact numbers). Other arguments may be present."""

    name = "tool_called_with"
    required_params = frozenset({"name", "args"})

    def __init__(self, spec: CheckSpec) -> None:
        super().__init__(spec)
        self.tool = self.param_str("name")
        args = self.params.get("args")
        if not isinstance(args, dict) or not args:
            raise ValueError(f"{self.name}: needs a non-empty 'args' mapping")
        self.args: dict[str, Any] = args

    def _matches(self, event: TraceEvent) -> bool:
        if event.kind != "tool_call" or event.name != self.tool:
            return False
        for key, want in self.args.items():
            got = get_path(event.args, key)
            if got is MISSING or not values_equal(got, want):
                return False
        return True

    async def _score(self, case: Case, out: CaseOutput) -> CheckResult:
        if any(self._matches(event) for event in out.trace):
            return self.result(1.0)
        # Argument names only, never values: they can be case data.
        keys = ", ".join(sorted(self.args))
        return self.result(0.0, f"no call to {self.tool!r} with matching {keys}")

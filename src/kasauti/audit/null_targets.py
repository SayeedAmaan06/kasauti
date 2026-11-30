"""Do-nothing targets: a sound suite must fail every one of them.

They answer locally and instantly, so auditing a suite with them costs no calls
to the system under test.
"""

from __future__ import annotations

import copy
from collections.abc import Callable, Mapping
from types import MappingProxyType
from typing import Any

from kasauti.models import Case, CaseOutput
from kasauti.protocols import Target


class _NullTarget:
    """Base for the do-nothing targets: ``call`` never raises, ``aclose`` holds nothing."""

    def _answer(self, case: Case) -> Any:
        raise NotImplementedError

    async def call(self, case: Case, trial: int) -> CaseOutput:
        return CaseOutput(case_id=case.id, trial=trial, output=self._answer(case))

    async def aclose(self) -> None:
        return None


class EmptyTarget(_NullTarget):
    """Returns ``{}`` for every case."""

    def _answer(self, case: Case) -> Any:
        return {}


class EchoTarget(_NullTarget):
    """Returns a copy of the case input."""

    def _answer(self, case: Case) -> Any:
        return copy.deepcopy(case.input)


class ConstantTarget(_NullTarget):
    """Returns one fixed value (a fresh copy each time) for every case."""

    def __init__(self, value: Any = None) -> None:
        self._value = copy.deepcopy(value)

    def _answer(self, case: Case) -> Any:
        return copy.deepcopy(self._value)


NULL_TARGETS: Mapping[str, Callable[..., Target]] = MappingProxyType(
    {"empty": EmptyTarget, "echo": EchoTarget, "constant": ConstantTarget}
)

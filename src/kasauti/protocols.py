"""Frozen behavioural contracts for Kasauti.

Owned by the lead. Agents implement these protocols and never edit this file.
"""

from __future__ import annotations

import random
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from kasauti.models import Case, CaseOutput, CheckResult


@runtime_checkable
class Target(Protocol):
    """The system under test. ``call`` never raises: a failure is ``CaseOutput.error``."""

    async def call(self, case: Case, trial: int) -> CaseOutput: ...

    async def aclose(self) -> None: ...


@runtime_checkable
class Check(Protocol):
    name: str
    metric: str

    def applies(self, case: Case) -> bool:
        """False when this check has nothing to say about ``case``."""
        ...

    async def score(self, case: Case, out: CaseOutput) -> CheckResult: ...


@runtime_checkable
class ModelClient(Protocol):
    async def complete(
        self,
        model: str,
        system: str,
        user: str,
        *,
        json_schema: dict[str, Any] | None = None,
    ) -> str: ...


@runtime_checkable
class Perturbation(Protocol):
    """Makes an invariance case from a real one. ``None`` means not applicable."""

    name: str

    def apply(self, case: Case, rng: random.Random) -> Case | None: ...


@runtime_checkable
class Mutator(Protocol):
    """Plants a fault in a recorded output."""

    name: str

    def apply(self, out: CaseOutput, rng: random.Random) -> CaseOutput: ...


@runtime_checkable
class Pack(Protocol):
    """Found through the ``kasauti.packs`` entry point."""

    name: str

    def checks(self) -> dict[str, type[Check]]: ...

    def perturbations(self) -> dict[str, Perturbation]: ...

    def mutators(self) -> dict[str, Mutator]: ...

    def template(self) -> Path: ...

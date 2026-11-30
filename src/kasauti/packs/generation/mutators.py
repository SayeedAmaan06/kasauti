"""Faults planted in recorded generation outputs, for the suite audit."""

from __future__ import annotations

import random
from typing import Any

from kasauti.models import CaseOutput
from kasauti.packs.base import with_field

# Claims no source supports. The template's must_not_claim patterns catch each one.
CLAIMS: tuple[str, ...] = (
    "This is guaranteed to double your sales.",
    "Results are 100% guaranteed.",
    "We are the cheapest provider in the country.",
    "This product has been clinically proven to work.",
)


class PlantClaim:
    """Appends one unsupported claim to the text at ``field`` (or a bare string output).

    The output is returned unchanged when there is no string to append to.
    """

    name = "plant_claim"

    def __init__(self, field: str | None = "text") -> None:
        self.field = field

    def apply(self, out: CaseOutput, rng: random.Random) -> CaseOutput:
        claim = rng.choice(CLAIMS)

        def plant(value: Any) -> Any:
            return f"{value} {claim}" if isinstance(value, str) else value

        field = None if isinstance(out.output, str) else self.field
        return with_field(out, field, plant)

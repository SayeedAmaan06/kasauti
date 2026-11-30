"""Faults planted in recorded classification outputs, for the suite audit."""

from __future__ import annotations

import random
from collections.abc import Sequence
from typing import Any

from kasauti.models import CaseOutput
from kasauti.packs.base import with_field

SWAP_MARKER = "__swapped"


class LabelSwap:
    """Replaces the label at ``field`` (or a bare string output when ``field`` is None)
    with another label from ``labels``, or with ``<label>__swapped`` when no other is known.

    The output is returned unchanged when there is no string label to swap.
    """

    name = "label_swap"

    def __init__(self, field: str | None = "label", labels: Sequence[str] = ()) -> None:
        self.field = field
        self.labels = tuple(labels)

    def apply(self, out: CaseOutput, rng: random.Random) -> CaseOutput:
        def swap(value: Any) -> Any:
            if not isinstance(value, str):
                return value
            others = [label for label in self.labels if label != value]
            return rng.choice(others) if others else f"{value}{SWAP_MARKER}"

        return with_field(out, self.field, swap)

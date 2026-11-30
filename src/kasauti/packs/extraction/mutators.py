"""Faults planted in recorded extraction outputs, for the suite audit.

Each mutator returns the output unchanged when it finds nothing to break.
"""

from __future__ import annotations

import random
from typing import Any

from kasauti.checks.text import to_decimal
from kasauti.models import CaseOutput
from kasauti.packs.extraction.checks import is_valid_gstin
from kasauti.perturb.operators import replace_at, string_paths

PathT = tuple[str | int, ...]
MONEY_KEYS = ("total", "amount", "tax", "price")
AMOUNT_SHIFTS = (1, 10, 100)
_CHECK_ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def _read(value: Any, path: PathT) -> Any:
    for part in path:
        value = value[part]
    return value


class CorruptGstin:
    """Changes the check character of one valid GSTIN, so its checksum fails."""

    name = "corrupt_gstin"

    def apply(self, out: CaseOutput, rng: random.Random) -> CaseOutput:
        paths = [p for p in string_paths(out.output) if is_valid_gstin(_read(out.output, p))]
        if not paths:
            return out
        path = rng.choice(paths)
        old = str(_read(out.output, path))
        replacement = rng.choice([c for c in _CHECK_ALPHABET if c != old[-1]])
        new_output = replace_at(out.output, path, lambda text: text[:-1] + replacement)
        return out.model_copy(update={"output": new_output})


def _is_amount(value: Any) -> bool:
    if isinstance(value, bool):
        return False
    return isinstance(value, int | float) or (
        isinstance(value, str) and to_decimal(value) is not None
    )


def _shifted(value: Any, shift: int) -> Any:
    """``value`` plus ``shift``: a number stays a number, a numeric string stays a string."""
    if isinstance(value, str):
        number = to_decimal(value)
        return value if number is None else str(number + shift)
    return value + shift


def _money_paths(value: Any, prefix: PathT = ()) -> list[PathT]:
    """Paths of amounts stored under a key that names money, keys in sorted order."""
    found: list[PathT] = []
    if isinstance(value, dict):
        for key in sorted(value, key=str):
            child = value[key]
            if _is_amount(child) and any(word in str(key).lower() for word in MONEY_KEYS):
                found.append((*prefix, key))
            else:
                found.extend(_money_paths(child, (*prefix, key)))
    elif isinstance(value, list):
        for i, item in enumerate(value):
            found.extend(_money_paths(item, (*prefix, i)))
    return found


class ShiftAmount:
    """Adds 1, 10 or 100 to one money field: a number, or a numeric string, under a key
    containing total, amount, tax or price. Strings are shifted in ``Decimal``."""

    name = "shift_amount"

    def apply(self, out: CaseOutput, rng: random.Random) -> CaseOutput:
        paths = _money_paths(out.output)
        if not paths:
            return out
        path = rng.choice(paths)
        shift = rng.choice(AMOUNT_SHIFTS)
        new_output = replace_at(out.output, path, lambda value: _shifted(value, shift))
        return out.model_copy(update={"output": new_output})

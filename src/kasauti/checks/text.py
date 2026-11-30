"""Text normalisation and value equality shared by the checks."""

from __future__ import annotations

import re
import unicodedata
from decimal import Decimal
from typing import Any

# Plain ASCII decimals, optionally with comma thousands separators in Western
# (1,234,567) or Indian (12,34,567) grouping. Rejects "1,5", "1_000" and exponents.
_NUMBER_TEXT = re.compile(r"[+-]?(?:\d{1,3}(?:,\d{2})*,\d{3}|\d+)(?:\.\d+)?", re.ASCII)


def normalize_text(text: str) -> str:
    """NFKC, casefold and collapse whitespace, so equivalent spellings compare equal.

    NFKC runs again after casefolding because casefold can produce text that is
    no longer in normal form.
    """
    folded = unicodedata.normalize("NFKC", unicodedata.normalize("NFKC", text).casefold())
    return " ".join(folded.split())


def to_decimal(value: Any) -> Decimal | None:
    """A number as ``Decimal``, or ``None`` when ``value`` is not a number.

    Accepts ints, floats (via their shortest repr), ``Decimal`` and numeric
    strings with thousands separators. Booleans are not numbers.
    """
    number = _raw_decimal(value)
    return number if number is not None and number.is_finite() else None


def _raw_decimal(value: Any) -> Decimal | None:
    number: Decimal | None = None
    if isinstance(value, bool):
        number = None
    elif isinstance(value, Decimal):
        number = value
    elif isinstance(value, int):
        number = Decimal(value)
    elif isinstance(value, float):
        # repr is the shortest round-tripping form; nan and inf parse as non-finite.
        number = Decimal(repr(value))
    elif isinstance(value, str) and _NUMBER_TEXT.fullmatch(value.strip()):
        number = Decimal(value.strip().replace(",", ""))
    return number


def _is_number(value: Any) -> bool:
    return isinstance(value, int | float | Decimal) and not isinstance(value, bool)


def values_equal(actual: Any, expected: Any) -> bool:
    """Equality for checks: normalised strings, exact decimal numbers, recursive containers."""
    if isinstance(actual, str) and isinstance(expected, str):
        return normalize_text(actual) == normalize_text(expected)
    if _is_number(actual) and _is_number(expected):
        # NaN and infinity become None and match nothing, not each other.
        left, right = to_decimal(actual), to_decimal(expected)
        return left is not None and right is not None and left == right
    if isinstance(actual, dict) and isinstance(expected, dict):
        return actual.keys() == expected.keys() and all(
            values_equal(actual[k], expected[k]) for k in expected
        )
    if isinstance(actual, list) and isinstance(expected, list):
        return len(actual) == len(expected) and all(
            values_equal(a, e) for a, e in zip(actual, expected, strict=True)
        )
    return type(actual) is type(expected) and bool(actual == expected)

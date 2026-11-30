"""Checks an invoice-style extraction needs beyond the core: GSTIN validity, items adding up."""

from __future__ import annotations

import re
import string
from decimal import Decimal
from typing import Any

from kasauti.checks.base import BaseCheck, FieldMissing
from kasauti.checks.text import to_decimal
from kasauti.models import Case, CaseOutput, CheckResult, CheckSpec
from kasauti.util import MISSING, get_path

# Two state digits, a PAN (five letters, four digits, a letter), an entity code, 'Z',
# and a check character.
GSTIN_FORMAT = re.compile(r"[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]")
GSTIN_LENGTH = 15
_ALPHABET = string.digits + string.ascii_uppercase
_BASE = len(_ALPHABET)


def gstin_check_char(first14: str) -> str:
    """The base-36 check character over the first fourteen characters of a GSTIN.

    Each character's value is multiplied by 1 or 2 alternately; the quotient and
    remainder of each product by 36 are summed; the check value makes the sum a
    multiple of 36.
    """
    if len(first14) != GSTIN_LENGTH - 1 or any(c not in _ALPHABET for c in first14):
        raise ValueError("need 14 characters from 0-9 and A-Z")
    total = 0
    for i, char in enumerate(first14):
        product = _ALPHABET.index(char) * (1 if i % 2 == 0 else 2)
        total += product // _BASE + product % _BASE
    return _ALPHABET[(_BASE - total % _BASE) % _BASE]


def gstin_problem(value: object) -> str | None:
    """Why ``value`` is not a valid GSTIN, or ``None`` when it is. Never quotes the value."""
    if not isinstance(value, str):
        return "GSTIN is not a string"
    if not GSTIN_FORMAT.fullmatch(value):
        return "GSTIN does not have the 15-character format"
    if gstin_check_char(value[:14]) != value[14]:
        return "GSTIN fails its checksum"
    return None


def is_valid_gstin(value: object) -> bool:
    """True for an upper-case 15-character GSTIN whose check character matches."""
    return gstin_problem(value) is None


class GstinValid(BaseCheck):
    """The field holds a valid GSTIN. ``allow_missing: true`` also passes null or ""."""

    name = "gstin_valid"
    optional_params = frozenset({"allow_missing"})

    def __init__(self, spec: CheckSpec) -> None:
        super().__init__(spec)
        allow = self.params.get("allow_missing", False)
        if not isinstance(allow, bool):
            raise ValueError(f"{self.name}: 'allow_missing' must be true or false")
        self.allow_missing = allow

    async def _score(self, case: Case, out: CaseOutput) -> CheckResult:
        value = self.actual(out)
        if self.allow_missing and value in (None, ""):
            return self.result(1.0, "no GSTIN, allowed")
        problem = gstin_problem(value)
        if problem is None:
            return self.result(1.0)
        return self.result(0.0, problem)


def _path_param(check: str, params: dict[str, Any], key: str, default: str) -> str:
    value = params.get(key, default)
    if not isinstance(value, str) or not value:
        raise ValueError(f"{check}: {key!r} must be a non-empty field path")
    return value


class LineItemsSum(BaseCheck):
    """The line-item amounts add up to the total, within ``tolerance``, exactly in Decimal.

    ``items`` (default ``items``), ``amount`` (default ``amount``) and ``total``
    (default ``total``) are paths inside ``field`` (default the whole output).
    """

    name = "line_items_sum"
    optional_params = frozenset({"items", "amount", "total", "tolerance"})

    def __init__(self, spec: CheckSpec) -> None:
        super().__init__(spec)
        self.items_path = _path_param(self.name, self.params, "items", "items")
        self.amount_path = _path_param(self.name, self.params, "amount", "amount")
        self.total_path = _path_param(self.name, self.params, "total", "total")
        tolerance = to_decimal(self.params.get("tolerance", 0))
        if tolerance is None or tolerance < 0:
            raise ValueError(f"{self.name}: 'tolerance' must be a number >= 0")
        self.tolerance: Decimal = tolerance

    def _read(self, root: Any, path: str) -> Any:
        value = get_path(root, path)
        if value is MISSING:
            raise FieldMissing(path if self.spec.field is None else f"{self.spec.field}.{path}")
        return value

    async def _score(self, case: Case, out: CaseOutput) -> CheckResult:
        root = self.actual(out)
        items = self._read(root, self.items_path)
        total = to_decimal(self._read(root, self.total_path))
        if not isinstance(items, list):
            return self.result(0.0, f"{self.items_path!r} is not a list")
        if total is None:
            return self.result(0.0, f"{self.total_path!r} is not a number")
        amounts = [to_decimal(get_path(item, self.amount_path)) for item in items]
        bad = [i for i, amount in enumerate(amounts) if amount is None]
        if bad:
            return self.result(0.0, f"item amount at index {bad[0]} is not a number")
        gap = abs(sum((a for a in amounts if a is not None), Decimal(0)) - total)
        if gap <= self.tolerance:
            return self.result(1.0)
        return self.result(0.0, f"items off by {gap} from the total, tolerance {self.tolerance}")

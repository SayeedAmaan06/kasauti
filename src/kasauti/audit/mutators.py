"""Output mutators: each plants one fault in a recorded output.

A mutator never touches the target and never mutates its input: it rebuilds the
containers along the path it changes and shares the rest. ``mutate`` says which
dotted path it touched (``$`` is the whole output) and returns ``None`` when the
output holds nothing it can change. Money stays integer or ``Decimal``.
"""

from __future__ import annotations

import math
import random
import re
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from types import MappingProxyType
from typing import Any, Protocol, runtime_checkable

from kasauti.models import CaseOutput
from kasauti.protocols import Mutator

Key = str | int
TreePath = tuple[Key, ...]
ROOT = "$"


@dataclass(frozen=True)
class Mutation:
    """A mutated copy of an output and the dotted path the fault was planted at."""

    output: CaseOutput
    path: str


@runtime_checkable
class PathMutator(Mutator, Protocol):
    """A ``Mutator`` that can also say where it planted its fault."""

    def mutate(self, out: CaseOutput, rng: random.Random) -> Mutation | None: ...


# ---- tree helpers ---------------------------------------------------------------


def dotted(path: TreePath) -> str:
    return ".".join(str(part) for part in path) if path else ROOT


def walk(value: Any, path: TreePath = ()) -> Iterator[tuple[TreePath, Any]]:
    """Every node of a JSON-like value, parents before children, in a stable order."""
    yield path, value
    if isinstance(value, dict):
        for key, child in value.items():
            yield from walk(child, (*path, key))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            yield from walk(child, (*path, index))


def get_at(value: Any, path: TreePath) -> Any:
    for part in path:
        value = value[part]
    return value


def replace_at(value: Any, path: TreePath, new: Any) -> Any:
    """A copy of ``value`` with the node at ``path`` replaced; ``value`` is untouched."""
    if not path:
        return new
    head, rest = path[0], path[1:]
    if isinstance(value, dict):
        return {**value, head: replace_at(value[head], rest, new)}
    if isinstance(value, list) and isinstance(head, int):
        return [*value[:head], replace_at(value[head], rest, new), *value[head + 1 :]]
    raise TypeError(f"cannot descend into {type(value).__name__}")


def delete_at(value: Any, path: TreePath) -> Any:
    """A copy of ``value`` without the dict entry or list item at ``path``."""
    parent_path, last = path[:-1], path[-1]
    parent = get_at(value, parent_path)
    if isinstance(parent, dict):
        smaller: Any = {k: v for k, v in parent.items() if k != last}
    else:
        smaller = [item for index, item in enumerate(parent) if index != last]
    return replace_at(value, parent_path, smaller)


def first_difference(old: Any, new: Any, path: TreePath = ()) -> TreePath | None:
    """The path of the first node that differs between two values, or ``None``."""
    if isinstance(old, dict) and isinstance(new, dict):
        for key in [*old, *(k for k in new if k not in old)]:
            if key not in old or key not in new:
                return (*path, key)
            found = first_difference(old[key], new[key], (*path, key))
            if found is not None:
                return found
        return None
    if isinstance(old, list) and isinstance(new, list) and len(old) == len(new):
        for index, (a, b) in enumerate(zip(old, new, strict=True)):
            found = first_difference(a, b, (*path, index))
            if found is not None:
                return found
        return None
    return None if type(old) is type(new) and old == new else path


# ---- the base mutator ------------------------------------------------------------


class OutputMutator:
    """Base: pick one candidate node with ``rng`` and rewrite it."""

    name: str = ""

    def _accepts(self, path: TreePath, value: Any) -> bool:
        raise NotImplementedError

    def _change(self, value: Any, rng: random.Random) -> Any:
        raise NotImplementedError

    def _rewrite(self, output: Any, path: TreePath, rng: random.Random) -> Any:
        return replace_at(output, path, self._change(get_at(output, path), rng))

    def mutate(self, out: CaseOutput, rng: random.Random) -> Mutation | None:
        if out.error is not None:
            return None
        candidates = [path for path, value in walk(out.output) if self._accepts(path, value)]
        if not candidates:
            return None
        path = rng.choice(candidates)
        changed = self._rewrite(out.output, path, rng)
        return Mutation(output=out.model_copy(update={"output": changed}), path=dotted(path))

    def apply(self, out: CaseOutput, rng: random.Random) -> CaseOutput:
        """The mutated output, or ``out`` itself when there is nothing to change."""
        mutation = self.mutate(out, rng)
        return out if mutation is None else mutation.output


# ---- the mutators ----------------------------------------------------------------


class DropField(OutputMutator):
    """Removes one key, at any depth."""

    name = "drop_field"

    def _accepts(self, path: TreePath, value: Any) -> bool:
        return bool(path) and isinstance(path[-1], str)

    def _rewrite(self, output: Any, path: TreePath, rng: random.Random) -> Any:
        return delete_at(output, path)


def _is_number(value: Any) -> bool:
    if isinstance(value, bool):
        return False
    if isinstance(value, Decimal):
        return value.is_finite()
    if isinstance(value, float):
        return math.isfinite(value)
    return isinstance(value, int)


class PerturbNumber(OutputMutator):
    """Moves one number up or down by ``pct`` percent, never by zero.

    An integer moves by the rounded percentage, at least 1, and stays an integer.
    A ``Decimal`` stays a ``Decimal``; a zero moves by one unit of its last place.
    """

    name = "perturb_number"

    def __init__(self, pct: float = 1.0) -> None:
        if not math.isfinite(pct) or pct <= 0:
            raise ValueError("perturb_number: 'pct' must be a number > 0")
        self.pct = pct

    def _accepts(self, path: TreePath, value: Any) -> bool:
        return _is_number(value)

    def _change(self, value: Any, rng: random.Random) -> Any:
        sign = rng.choice((-1, 1))
        if isinstance(value, Decimal):
            moved = value * (1 + sign * Decimal(str(self.pct)) / 100)
            if moved == value:
                exponent = value.as_tuple().exponent
                unit = Decimal(1).scaleb(exponent if isinstance(exponent, int) else 0)
                moved = value + sign * unit
            return moved
        if isinstance(value, int):
            exact = Decimal(abs(value)) * Decimal(str(self.pct)) / 100
            step = max(1, int(exact.quantize(Decimal(1), rounding=ROUND_HALF_UP)))
            return value + sign * step
        if value == 0:
            return float(sign)
        moved = value * (1 + sign * self.pct / 100)
        if not math.isfinite(moved):
            moved = value * (1 - self.pct / 100)
        if moved == value:  # subnormal: the product rounds back to the input
            moved = value + sign * math.ulp(value)
        return moved


# A date at the start of a string: ISO ``YYYY-MM-DD`` or day-first ``D/M/YYYY``
# (``/``, ``-`` or ``.``), optionally followed by a time.
_ISO = re.compile(r"^(\d{4})-(\d{2})-(\d{2})(?=$|[T ])")
_DMY = re.compile(r"^(\d{1,2})([/.-])(\d{1,2})\2(\d{4})(?=$|[T ])")


@dataclass(frozen=True)
class _DateText:
    """A date found at the start of a string, with what is needed to write it back."""

    when: date
    iso: bool
    sep: str
    day_text: str
    month_text: str
    year_text: str
    rest: str

    def render(self, when: date) -> str:
        if self.iso:
            return f"{when.year:04d}-{when.month:02d}-{when.day:02d}{self.rest}"
        day = str(when.day).zfill(len(self.day_text))
        month = str(when.month).zfill(len(self.month_text))
        return f"{day}{self.sep}{month}{self.sep}{when.year:04d}{self.rest}"

    def swapped(self) -> str:
        if self.iso:
            return f"{self.year_text}-{self.day_text}-{self.month_text}{self.rest}"
        return f"{self.month_text}{self.sep}{self.day_text}{self.sep}{self.year_text}{self.rest}"


def _parse_date_text(value: Any) -> _DateText | None:
    if not isinstance(value, str):
        return None
    if iso := _ISO.match(value):
        year, month, day = iso.group(1), iso.group(2), iso.group(3)
        sep, is_iso, end = "-", True, iso.end()
    elif dmy := _DMY.match(value):
        day, sep, month, year = dmy.group(1), dmy.group(2), dmy.group(3), dmy.group(4)
        is_iso, end = False, dmy.end()
    else:
        return None
    try:
        when = date(int(year), int(month), int(day))
    except ValueError:
        return None
    return _DateText(when, is_iso, sep, day, month, year, value[end:])


class ShiftDate(OutputMutator):
    """Moves one date forward or back by ``days``, keeping its format."""

    name = "shift_date"

    def __init__(self, days: int = 1) -> None:
        if days == 0:
            raise ValueError("shift_date: 'days' must not be 0")
        self.days = days

    def _accepts(self, path: TreePath, value: Any) -> bool:
        return _parse_date_text(value) is not None

    def _change(self, value: Any, rng: random.Random) -> Any:
        found = _parse_date_text(value)
        if found is None:  # pragma: no cover - _accepts already parsed it
            raise ValueError("not a date")
        offset = timedelta(days=rng.choice((-1, 1)) * self.days)
        try:
            return found.render(found.when + offset)
        except OverflowError:
            return found.render(found.when - offset)


class SwapDayMonth(OutputMutator):
    """Swaps day and month in one date where both readings are valid and differ."""

    name = "swap_day_month"

    def _accepts(self, path: TreePath, value: Any) -> bool:
        found = _parse_date_text(value)
        return found is not None and found.when.day <= 12 and found.when.day != found.when.month

    def _change(self, value: Any, rng: random.Random) -> Any:
        found = _parse_date_text(value)
        if found is None:  # pragma: no cover - _accepts already parsed it
            raise ValueError("not a date")
        return found.swapped()


class TruncateItems(OutputMutator):
    """Drops the last ``n`` items of one non-empty list."""

    name = "truncate_items"

    def __init__(self, n: int = 1) -> None:
        if n < 1:
            raise ValueError("truncate_items: 'n' must be >= 1")
        self.n = n

    def _accepts(self, path: TreePath, value: Any) -> bool:
        return isinstance(value, list) and len(value) > 0

    def _change(self, value: Any, rng: random.Random) -> Any:
        return list(value[: -self.n]) if len(value) > self.n else []


class BlankString(OutputMutator):
    """Replaces one non-blank string with ``""``."""

    name = "blank_string"

    def _accepts(self, path: TreePath, value: Any) -> bool:
        return isinstance(value, str) and bool(value.strip())

    def _change(self, value: Any, rng: random.Random) -> Any:
        return ""


MUTATORS: Mapping[str, Callable[..., OutputMutator]] = MappingProxyType(
    {
        cls.name: cls
        for cls in (DropField, PerturbNumber, ShiftDate, SwapDayMonth, TruncateItems, BlankString)
    }
)

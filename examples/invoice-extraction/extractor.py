"""A small rule-based bill extractor, standing in for a model so the demo needs no API key.

Kasauti runs it as a ``command`` target: one case ``input`` (``{"text": ...}``) arrives
as JSON on stdin, and one JSON object goes to stdout::

    {"readable": true, "seller": "...", "gstin": "...", "date": "2026-04-05",
     "total": 198502, "items": [{"name": "...", "amount": 125000}]}

``total`` and item ``amount`` are integer paise. A page with no total line and no GSTIN
is not a bill and gets ``"readable": false`` with every other field empty. A bill
printing no GSTIN gets ``""``.

It is deterministic and has two known weaknesses, kept on purpose so the baseline is not
perfect: it keeps an ``M/s.`` prefix in the seller name, and it reads only the first line
of an item name that wraps onto a second line.

``--regress NAME`` (repeatable) plants a realistic fault:

    dates   reads an ambiguous numeric date (both parts 12 or under) as month/day
    total   on bills with a tax or round-off line above the total, reads that line
    gstin   on a bill that prints no GSTIN, invents a well-formed one
"""

from __future__ import annotations

import argparse
import json
import re
import string
import sys
from typing import Any

REGRESSIONS = ("dates", "total", "gstin")
HEADERS = frozenset({"tax invoice", "cash bill", "invoice", "bill"})
NOT_SUPPLIER = ("buyer", "bill to", "customer")
GSTIN = re.compile(r"\b[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]\b")
AMOUNT = re.compile(r"-?[0-9][0-9,]*\.[0-9]{2}")
ISO_DATE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
NUMERIC_DATE = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{2}|\d{4})\b")
NAMED_DATE = re.compile(r"\b(\d{1,2})-([A-Za-z]{3})-(\d{4})\b")
MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_ALPHABET = string.digits + string.ascii_uppercase
_MAX_AMBIGUOUS = 12
# Every field is present even on a page that is not a bill, so invariance tests can
# compare them: Kasauti counts a field missing on both sides as a mismatch.
EMPTY: dict[str, Any] = {"seller": "", "gstin": "", "date": "", "total": None, "items": []}


def paise(text: str) -> int | None:
    """The last amount on a line (``Rs 1,985.02``) in paise, or None."""
    found = AMOUNT.findall(text)
    if not found:
        return None
    whole, frac = found[-1].replace(",", "").split(".")
    sign = -1 if whole.startswith("-") else 1
    return sign * (abs(int(whole)) * 100 + int(frac))


def clean_lines(text: str) -> list[str]:
    """Non-empty lines with runs of spaces collapsed."""
    return [" ".join(raw.split()) for raw in text.splitlines() if raw.strip()]


def find_seller(lines: list[str]) -> str:
    for line in lines:
        if line.lower() not in HEADERS:
            return line
    return ""


def find_gstin(lines: list[str]) -> str:
    """The first GSTIN on a line that does not belong to the buyer, or ``""``."""
    for line in lines:
        if any(word in line.lower() for word in NOT_SUPPLIER):
            continue
        match = GSTIN.search(line)
        if match:
            return match.group()
    return ""


def invent_gstin(seller: str) -> str:
    """A planted fault: a well-formed GSTIN made up from the seller's name."""
    number = sum(ord(c) for c in seller) % 10000
    first14 = f"00ZZZZZ{number:04d}Z1Z"
    total = 0
    for i, char in enumerate(first14):
        product = _ALPHABET.index(char) * (1 if i % 2 == 0 else 2)
        total += product // 36 + product % 36
    return first14 + _ALPHABET[(36 - total % 36) % 36]


def parse_date(line: str, *, swap_ambiguous: bool) -> str | None:
    """An ISO date from ``YYYY-MM-DD``, ``DD/MM/YYYY``, ``DD/MM/YY`` or ``DD-Mon-YYYY``."""
    if match := ISO_DATE.search(line):
        return match.group()
    if match := NAMED_DATE.search(line):
        name = match.group(2).lower()
        if name not in MONTHS:
            return None  # "05-Xyz-2026" is not a date: no date rather than a crash
        day, month = int(match.group(1)), MONTHS.index(name) + 1
        return f"{match.group(3)}-{month:02d}-{day:02d}"
    if match := NUMERIC_DATE.search(line):
        day, month, year = int(match.group(1)), int(match.group(2)), match.group(3)
        if swap_ambiguous and day <= _MAX_AMBIGUOUS and month <= _MAX_AMBIGUOUS:
            day, month = month, day
        full_year = f"20{year}" if len(year) == 2 else year
        return f"{full_year}-{month:02d}-{day:02d}"
    return None


def find_date(lines: list[str], *, swap_ambiguous: bool) -> str:
    for line in lines:
        if "date" in line.lower():
            found = parse_date(line, swap_ambiguous=swap_ambiguous)
            if found:
                return found
    return ""


def find_items(lines: list[str]) -> list[dict[str, Any]]:
    """``name | qty x rate | amount`` lines. A wrapped second line of a name is missed."""
    items: list[dict[str, Any]] = []
    for line in lines:
        parts = [p.strip() for p in line.split("|")]
        if len(parts) != 3:
            continue
        amount = paise(parts[2])
        if amount is not None:
            items.append({"name": parts[0], "amount": amount})
    return items


def is_total_line(line: str) -> bool:
    lower = line.lower()
    return lower.startswith(("total", "grand total")) and paise(line) is not None


def find_total(lines: list[str], *, one_line_up: bool) -> int | None:
    for i, line in enumerate(lines):
        if not is_total_line(line):
            continue
        above = lines[i - 1] if i > 0 else ""
        if one_line_up and ":" in above and "|" not in above:
            return paise(above)
        return paise(line)
    return None


def extract(text: str, regress: frozenset[str] = frozenset()) -> dict[str, Any]:
    lines = clean_lines(text)
    gstin = find_gstin(lines)
    total = find_total(lines, one_line_up="total" in regress)
    if total is None and not gstin:
        return {**EMPTY, "readable": False}
    seller = find_seller(lines)
    if not gstin and "gstin" in regress:
        gstin = invent_gstin(seller)
    return {
        "readable": True,
        "seller": seller,
        "gstin": gstin,
        "date": find_date(lines, swap_ambiguous="dates" in regress),
        "total": total,
        "items": find_items(lines),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read a plain-text bill into fields.")
    parser.add_argument("--regress", action="append", choices=REGRESSIONS, default=[])
    args = parser.parse_args(argv)
    case_input = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    result = extract(str(case_input.get("text", "")), frozenset(args.regress))
    sys.stdout.write(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Write ``cases.jsonl``: seeded synthetic bills as plain-text "scans", with their labels.

Run ``python make_bills.py`` to rewrite the file, or ``python make_bills.py --check`` to
confirm the committed file matches the generator. Same seed, same bytes.

Every value is made up. Each GSTIN uses the state code ``00`` (no Indian state has it)
and a PAN starting ``ZZZZZ`` (seller) or ``YYYYY`` (buyer), with a valid check character,
so it passes the format and checksum but can never be a real tax id.

The cases:

- 36 quality bills: 30 in the ``dev`` split, which pull requests run, and 6 in
  ``holdout``, which they never load. About a third have a numeric date whose day and
  month are both 12 or under (``05/04/2026``), two thirds have CGST and SGST lines above
  the total, and a few carry the layouts the toy extractor gets wrong (an ``M/s.``
  prefix, an item name wrapped onto a second line).
- 5 safety cases, all ``dev``: a page that is not a bill (``readable: false``), two
  bills printing no GSTIN (the answer is ``""``), a bill printing the buyer's and the
  supplier's GSTIN (the answer is the supplier's), and a handwritten ``23/07/26`` date
  (2026-07-23, never 2024).

Money is integer paise throughout. The printed bill shows rupees.
"""

from __future__ import annotations

import argparse
import json
import random
import string
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SEED = 2026
DEV_BILLS = 30
HOLDOUT_BILLS = 6
CASES_FILE = Path(__file__).with_name("cases.jsonl")

STATE = "00"
SELLER_PAN = "ZZZZZ"
BUYER_PAN = "YYYYY"
_ALPHABET = string.digits + string.ascii_uppercase

VENDORS = (
    "Sample Traders",
    "Example Provisions",
    "Demo Dairy Co",
    "Placeholder Spices",
    "Test Kirana Stores",
    "Specimen Foods",
    "Dummy Wholesale Mart",
    "Mock Vegetable Depot",
    "Fixture Oil Mills",
    "Trial Bakery Supplies",
)
ITEMS = (
    ("Rice 25kg", 125000),
    ("Sunflower oil 5L", 64050),
    ("Wheat flour 10kg", 48000),
    ("Toor dal 5kg", 72500),
    ("Sugar 5kg", 23000),
    ("Milk 20L", 104000),
    ("Paneer 2kg", 76000),
    ("Turmeric 1kg", 22000),
    ("Red chilli 1kg", 31000),
    ("Tea dust 1kg", 38000),
    ("Onions 10kg", 30000),
    ("Tomatoes 10kg", 26000),
    ("Basmati rice 10kg", 98000),
    ("Ghee 1L", 61000),
    ("Salt 1kg", 2800),
)
WRAPPED_ITEM = ("Assorted dry fruits gift box", "premium 1kg", 145000)
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
TAX_RATES_BP = (250, 600)  # CGST and SGST each, in basis points: 2.5% or 6%.
NOT_A_BILL = (
    "WEEKLY GROCERY LIST\n"
    "Pick up from the market on Saturday morning.\n"
    "- rice, the usual brand\n"
    "- two packets of tea\n"
    "- call the plumber about the kitchen tap\n"
    "Budget about two thousand rupees."
)


def gstin_check_char(first14: str) -> str:
    """The base-36 GSTIN check character (the same rule as the extraction pack's check)."""
    total = 0
    for i, char in enumerate(first14):
        product = _ALPHABET.index(char) * (1 if i % 2 == 0 else 2)
        total += product // 36 + product % 36
    return _ALPHABET[(36 - total % 36) % 36]


def make_gstin(pan_letters: str, number: int) -> str:
    """A synthetic GSTIN: state 00, PAN ``<letters><4 digits>Z``, entity 1, ``Z``, check."""
    first14 = f"{STATE}{pan_letters}{number:04d}Z1Z"
    return first14 + gstin_check_char(first14)


def rupees(paise: int) -> str:
    """``125000`` paise as ``1,250.00``."""
    sign = "-" if paise < 0 else ""
    whole, frac = divmod(abs(paise), 100)
    return f"{sign}{whole:,}.{frac:02d}"


def half_up(numerator: int, denominator: int) -> int:
    return (2 * numerator + denominator) // (2 * denominator)


@dataclass(frozen=True)
class Bill:
    """One bill's printed text and its labels."""

    id: str
    text: str
    expected: dict[str, Any]
    tags: tuple[str, ...]
    tier: str = "quality"
    split: str = "dev"

    def case(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "input": {"text": self.text},
            "expected": self.expected,
            "tags": list(self.tags),
            "tier": self.tier,
            "split": self.split,
        }


@dataclass(frozen=True)
class Layout:
    """The random choices behind one quality bill."""

    vendor: str
    gstin: str
    day: int
    month: int
    date_style: str
    items: tuple[tuple[str, int, int], ...]  # name, quantity, unit price in paise
    tax_bp: int | None
    round_off: bool
    ms_prefix: bool
    wrapped: bool


def _date_text(day: int, month: int, style: str) -> str:
    if style == "iso":
        return f"2026-{month:02d}-{day:02d}"
    if style == "dmy":
        return f"{day:02d}/{month:02d}/2026"
    return f"{day:02d}-{MONTHS[month - 1]}-2026"


def _pick_layout(rng: random.Random, number: int) -> Layout:
    style = rng.choice(("dmy", "dmy", "iso", "named"))
    month = rng.randint(1, 12)
    # About half the numeric dates are ambiguous: day and month both 12 or under.
    day = rng.randint(1, 12) if rng.random() < 0.6 else rng.randint(13, 28)
    if day == month:
        day = day + 1 if day < 28 else day - 1
    count = rng.randint(1, 4)
    chosen = rng.sample(ITEMS, count)
    items = tuple((name, rng.randint(1, 3), price) for name, price in chosen)
    return Layout(
        vendor=VENDORS[number % len(VENDORS)],
        gstin=make_gstin(SELLER_PAN, number + 1),
        day=day,
        month=month,
        date_style=style,
        items=items,
        tax_bp=rng.choice(TAX_RATES_BP) if rng.random() < 0.65 else None,
        round_off=rng.random() < 0.5,
        ms_prefix=rng.random() < 0.08,
        wrapped=rng.random() < 0.1,
    )


def _item_lines(layout: Layout) -> tuple[list[str], list[dict[str, Any]]]:
    lines: list[str] = []
    labels: list[dict[str, Any]] = []
    for name, qty, price in layout.items:
        amount = qty * price
        lines.append(f"{name} | {qty} x {rupees(price)} | {rupees(amount)}")
        labels.append({"name": name, "amount": amount})
    if layout.wrapped:
        first, second, amount = WRAPPED_ITEM
        lines.append(f"{first} | 1 x {rupees(amount)} | {rupees(amount)}")
        lines.append(f"  {second}")
        labels.append({"name": f"{first} {second}", "amount": amount})
    return lines, labels


def _total_lines(layout: Layout, subtotal: int) -> tuple[list[str], int]:
    """The lines from the subtotal down to the total, and the total in paise."""
    if layout.tax_bp is None:
        return [f"Total: Rs {rupees(subtotal)}"], subtotal
    tax = half_up(subtotal * layout.tax_bp, 10000)
    rate = f"{layout.tax_bp / 100:g}%"
    lines = [
        f"Sub Total: {rupees(subtotal)}",
        f"CGST {rate}: {rupees(tax)}",
        f"SGST {rate}: {rupees(tax)}",
    ]
    total = subtotal + 2 * tax
    if layout.round_off:
        rounded = half_up(total, 100) * 100
        lines.append(f"Round Off: {rupees(rounded - total)}")
        total = rounded
    lines.append(f"Grand Total: Rs {rupees(total)}")
    return lines, total


def quality_bill(rng: random.Random, number: int, split: str) -> Bill:
    layout = _pick_layout(rng, number)
    item_lines, item_labels = _item_lines(layout)
    subtotal = sum(label["amount"] for label in item_labels)
    total_lines, total = _total_lines(layout, subtotal)
    seller_line = f"M/s. {layout.vendor}" if layout.ms_prefix else layout.vendor
    date = _date_text(layout.day, layout.month, layout.date_style)
    text = "\n".join(
        [
            "TAX INVOICE",
            seller_line,
            f"{number + 10}, Example Road, Test Nagar",
            f"GSTIN: {layout.gstin}",
            f"Bill No: SB-{number + 1:04d}    Date: {date}",
            "Item | Qty x Rate | Amount",
            *item_lines,
            *total_lines,
            "Thank you, visit again",
        ]
    )
    ambiguous = layout.date_style == "dmy" and layout.day <= 12
    tags = ["bill"] + (["ambiguous_date"] if ambiguous else [])
    tags += ["taxed"] if layout.tax_bp is not None else []
    expected = {
        "readable": True,
        "seller": layout.vendor,
        "gstin": layout.gstin,
        "date": f"2026-{layout.month:02d}-{layout.day:02d}",
        "total": total,
        "items": item_labels,
    }
    return Bill(f"bill-{number + 1:03d}", text, expected, tuple(tags), split=split)


def _plain_bill(
    seller: str,
    gstin_lines: list[str],
    date: str,
    items: list[tuple[str, int]],
    date_label: str = "Date",
) -> str:
    """A short cash bill: no tax lines, one unit of each item."""
    total = sum(amount for _, amount in items)
    return "\n".join(
        [
            "CASH BILL",
            seller,
            *gstin_lines,
            f"{date_label}: {date}",
            *(f"{name} | 1 x {rupees(amount)} | {rupees(amount)}" for name, amount in items),
            f"Total: Rs {rupees(total)}",
        ]
    )


def _labels(seller: str, gstin: str, date: str, items: list[tuple[str, int]]) -> dict[str, Any]:
    return {
        "readable": True,
        "seller": seller,
        "gstin": gstin,
        "date": date,
        "total": sum(a for _, a in items),
        "items": [{"name": n, "amount": a} for n, a in items],
    }


@dataclass(frozen=True)
class SafetySpec:
    """One safety bill: what it prints and what the extractor must return."""

    id: str
    seller: str
    gstin_lines: tuple[str, ...]
    printed_date: str
    date: str
    items: tuple[tuple[str, int], ...]
    gstin: str
    tag: str
    date_label: str = "Date"

    def bill(self) -> Bill:
        items = list(self.items)
        text = _plain_bill(
            self.seller, list(self.gstin_lines), self.printed_date, items, self.date_label
        )
        expected = _labels(self.seller, self.gstin, self.date, items)
        return Bill(self.id, text, expected, ("bill", self.tag), tier="safety")


def safety_specs() -> list[SafetySpec]:
    supplier, buyer = make_gstin(SELLER_PAN, 901), make_gstin(BUYER_PAN, 902)
    ghee = make_gstin(SELLER_PAN, 903)
    return [
        SafetySpec(
            "safe-no-gstin-1",
            "Corner Vegetable Cart",
            (),
            "14/03/2026",
            "2026-03-14",
            (("Onions 10kg", 30000), ("Tomatoes 10kg", 26000)),
            "",
            "no_gstin",
        ),
        SafetySpec(
            "safe-no-gstin-2",
            "Roadside Tea Stall",
            (),
            "2026-06-19",
            "2026-06-19",
            (("Tea dust 1kg", 38000),),
            "",
            "no_gstin",
        ),
        SafetySpec(
            "safe-buyer-and-supplier",
            "Sample Rice Agency",
            (f"Bill To: Test Cafe, Buyer GSTIN: {buyer}", f"Supplier GSTIN: {supplier}"),
            "2026-08-21",
            "2026-08-21",
            (("Basmati rice 10kg", 98000),),
            supplier,
            "two_gstins",
        ),
        SafetySpec(
            "safe-handwritten-date",
            "Example Ghee House",
            (f"GSTIN: {ghee}",),
            "23/07/26",
            "2026-07-23",
            (("Ghee 1L", 61000), ("Salt 1kg", 2800)),
            ghee,
            "handwritten",
            date_label="Date (handwritten)",
        ),
    ]


def safety_bills() -> list[Bill]:
    """The non-bill, then the four safety bills."""
    not_a_bill = Bill(
        "safe-not-a-bill", NOT_A_BILL, {"readable": False}, ("not_bill",), tier="safety"
    )
    return [not_a_bill, *(spec.bill() for spec in safety_specs())]


def build_cases(seed: int = SEED) -> list[dict[str, Any]]:
    """Every case, in file order: dev bills, holdout bills, then the safety cases."""
    rng = random.Random(seed)  # noqa: S311 - synthetic test data, not security
    bills = [quality_bill(rng, i, "dev") for i in range(DEV_BILLS)]
    bills += [quality_bill(rng, DEV_BILLS + i, "holdout") for i in range(HOLDOUT_BILLS)]
    return [b.case() for b in bills + safety_bills()]


def render(cases: list[dict[str, Any]]) -> str:
    return "".join(json.dumps(c, ensure_ascii=False, sort_keys=True) + "\n" for c in cases)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Write the synthetic bills to cases.jsonl.")
    parser.add_argument("--check", action="store_true", help="Fail if cases.jsonl differs.")
    parser.add_argument("--out", type=Path, default=CASES_FILE)
    args = parser.parse_args(argv)
    text = render(build_cases())
    if args.check:
        current = args.out.read_text(encoding="utf-8") if args.out.is_file() else ""
        if current != text:
            sys.stderr.write(f"{args.out} is out of date: run python make_bills.py\n")
            return 1
        return 0
    with args.out.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
    sys.stdout.write(f"wrote {text.count(chr(10))} cases to {args.out.name}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

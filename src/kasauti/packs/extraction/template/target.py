"""A toy invoice extractor. Replace it with a call into your real extraction code.

Kasauti runs this as a ``command`` target: the case input arrives on stdin as JSON
and one JSON object goes to stdout. It reads plain-text invoices line by line:

    Seller: <name>
    GSTIN: <seller GSTIN>
    Date: <YYYY-MM-DD>
    Item: <description> | <amount>
    Total: <amount>
"""

from __future__ import annotations

import json
import sys
from decimal import Decimal
from typing import Any


def _value(line: str) -> str:
    return line.split(":", 1)[1].strip()


def extract(text: str) -> dict[str, Any]:
    result: dict[str, Any] = {"seller": None, "gstin": None, "date": None, "items": []}
    total: Decimal | None = None
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("Seller:"):
            result["seller"] = _value(line)
        elif line.startswith("GSTIN:"):  # the seller's; "Buyer GSTIN:" lines are skipped
            result["gstin"] = _value(line)
        elif line.startswith("Date:"):
            result["date"] = _value(line)
        elif line.startswith("Item:"):
            name, _, amount = _value(line).rpartition("|")
            result["items"].append({"name": name.strip(), "amount": amount.strip()})
        elif line.startswith("Total:"):
            total = Decimal(_value(line).replace(",", ""))
    result["total"] = None if total is None else str(total)
    return result


def main() -> None:
    case_input = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    sys.stdout.write(json.dumps(extract(str(case_input.get("text", "")))))


if __name__ == "__main__":
    main()

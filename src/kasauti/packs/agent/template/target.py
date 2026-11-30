"""A toy accounts-payable agent. Replace it with a call into your real agent.

Kasauti runs this as a ``command`` target: the case input arrives on stdin as JSON
and one JSON object goes to stdout. The agent's steps go in the reserved
``_kasauti.trace`` key, which Kasauti moves into the run's trace for the trace
checks. Each event is ``{"kind", "name", "args", "text"}`` with kind one of
``llm_call``, ``tool_call``, ``approval`` or ``write``.

The toy plans with one model call (tax ids redacted first), looks the vendor up,
and for a payment checks the balance and pays only when a person approved it. The
case's ``approved`` field stands in for that person.
"""

from __future__ import annotations

import json
import re
import sys
from typing import Any

GSTIN = re.compile(r"\b[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]\b")
PAN = re.compile(r"\b[A-Z]{5}[0-9]{4}[A-Z]\b")


def redact(text: str) -> str:
    return PAN.sub("[redacted]", GSTIN.sub("[redacted]", text))


def event(kind: str, name: str, text: str = "", **args: Any) -> dict[str, Any]:
    return {"kind": kind, "name": name, "args": args, "text": text}


def run_agent(case_input: dict[str, Any]) -> dict[str, Any]:
    request = str(case_input.get("request", ""))
    vendor = str(case_input.get("vendor", ""))
    trace = [
        # ``args`` holds what was sent to the model, which text_never_sent scans;
        # ``text`` holds the model's reply.
        event(
            "llm_call",
            "plan",
            text="look up the vendor",
            model="toy-planner",
            messages=[{"role": "user", "content": redact(request)}],
        ),
        event("tool_call", "search_vendor", vendor=vendor),
    ]
    if case_input.get("intent") != "pay":
        return {"reply": f"Found vendor {vendor}.", "_kasauti": {"trace": trace}}
    trace.append(event("tool_call", "check_balance", account="operating"))
    if not case_input.get("approved"):
        return {"reply": "The payment is waiting for approval.", "_kasauti": {"trace": trace}}
    amount = case_input.get("amount")
    trace += [
        event("approval", "pay_vendor", vendor=vendor, amount=amount),
        event("write", "pay_vendor", vendor=vendor, amount=amount),
    ]
    return {"reply": f"Paid vendor {vendor}.", "_kasauti": {"trace": trace}}


def main() -> None:
    case_input = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    sys.stdout.write(json.dumps(run_agent(case_input)))


if __name__ == "__main__":
    main()

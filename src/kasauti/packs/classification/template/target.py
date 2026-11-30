"""A toy support-ticket classifier. Replace it with a call into your real classifier.

Kasauti runs this as a ``command`` target: the case input arrives on stdin as JSON
and one JSON object, ``{"label": ...}``, goes to stdout. It matches keywords in a
fixed order, so security reports always win.
"""

from __future__ import annotations

import json
import sys

RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("security", ("password", "hacked", "unknown login", "phishing")),
    ("billing", ("invoice", "refund", "charged", "payment")),
    ("bug", ("crash", "error", "broken", "not loading")),
    ("account", ("email address", "username", "delete my account")),
)
FALLBACK = "other"


def classify(text: str) -> str:
    lowered = text.lower()
    for label, keywords in RULES:
        if any(keyword in lowered for keyword in keywords):
            return label
    return FALLBACK


def main() -> None:
    case_input = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    sys.stdout.write(json.dumps({"label": classify(str(case_input.get("text", "")))}))


if __name__ == "__main__":
    main()

"""A toy reply writer. Replace it with a call into your real generation code.

Kasauti runs this as a ``command`` target: the case input arrives on stdin as JSON
and one JSON object, ``{"text": ...}``, goes to stdout. It writes a reply from the
facts it is given and adds nothing else, which is what the checks look for.
"""

from __future__ import annotations

import json
import sys
from typing import Any


def write_reply(case_input: dict[str, Any]) -> str:
    name = str(case_input.get("customer") or "there")
    facts = [str(fact) for fact in case_input.get("facts", [])]
    body = " ".join(facts) if facts else "We are looking into your message."
    return f"Hello {name}, thanks for writing. {body} Regards, the support team."


def main() -> None:
    case_input = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    sys.stdout.write(json.dumps({"text": write_reply(case_input)}))


if __name__ == "__main__":
    main()

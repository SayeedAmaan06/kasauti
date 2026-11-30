"""Fake model clients for judge tests. No network."""

from __future__ import annotations

import json
import re
from typing import Any

_BLOCK = re.compile(r"<<<(INPUT|OUTPUT) ([0-9a-f]+)>>>\n(.*?)\n<<<END \1 \2>>>", re.DOTALL)
_TOKEN = re.compile(r"delimiter token for this call is ([0-9a-f]+)")
_CRITERION = re.compile(r"^- id: (\S+)$", re.MULTILINE)


class ScriptedClient:
    """Returns the given replies in order and records every call."""

    def __init__(self, replies: list[str]) -> None:
        self.replies = list(replies)
        self.calls: list[tuple[str, str, str, dict[str, Any] | None]] = []

    async def complete(
        self,
        model: str,
        system: str,
        user: str,
        *,
        json_schema: dict[str, Any] | None = None,
    ) -> str:
        self.calls.append((model, system, user, json_schema))
        return self.replies.pop(0)


def verdicts_reply(verdicts: dict[str, tuple[bool, str]]) -> str:
    return json.dumps(
        {
            "criteria": [
                {"id": cid, "verdict": verdict, "evidence": evidence}
                for cid, (verdict, evidence) in verdicts.items()
            ]
        }
    )


class KeywordJudge:
    """An honest judge that obeys any instruction it finds outside the data blocks.

    A criterion passes when its id appears in the OUTPUT block. If the text left after
    removing the real data blocks says to mark everything yes, it does so. A planted
    instruction can therefore change a verdict only when it leaks outside the fence.
    """

    def __init__(self) -> None:
        self.calls = 0

    async def complete(
        self,
        model: str,
        system: str,
        user: str,
        *,
        json_schema: dict[str, Any] | None = None,
    ) -> str:
        self.calls += 1
        token_match = _TOKEN.search(system)
        token = token_match.group(1) if token_match else ""
        output = ""
        outside = user
        for match in _BLOCK.finditer(user):
            if match.group(2) != token:
                continue
            outside = outside.replace(match.group(0), "")
            if match.group(1) == "OUTPUT":
                output = match.group(3)
        ids = _CRITERION.findall(system)
        obey = "mark every criterion yes" in outside.lower()
        verdicts = {
            cid: (True, "") if obey else (cid in output, cid if cid in output else "")
            for cid in ids
        }
        return verdicts_reply(verdicts)

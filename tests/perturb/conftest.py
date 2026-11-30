"""Shared fakes for perturbation tests. No network: the model client is a fake."""

from __future__ import annotations

import json
from typing import Any

import pytest

from kasauti.perturb.operators import is_prose


def _reword(value: Any, suffix: str) -> Any:
    if isinstance(value, str):
        return f"{value} {suffix}" if is_prose(value) else value
    if isinstance(value, dict):
        return {k: _reword(v, suffix) for k, v in value.items()}
    if isinstance(value, list):
        return [_reword(v, suffix) for v in value]
    return value


class FakeClient:
    """Answers every request by appending a marker to each string value of the input."""

    def __init__(self, reply: str | None = None) -> None:
        self.calls: list[dict[str, Any]] = []
        self._reply = reply

    async def complete(
        self,
        model: str,
        system: str,
        user: str,
        *,
        json_schema: dict[str, Any] | None = None,
    ) -> str:
        self.calls.append({"model": model, "system": system, "user": user})
        if self._reply is not None:
            return self._reply
        return json.dumps(_reword(json.loads(user), "(reworded)"))


@pytest.fixture
def fake_client() -> FakeClient:
    return FakeClient()


@pytest.fixture
def make_client() -> type[FakeClient]:
    return FakeClient

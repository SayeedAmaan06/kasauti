"""Shared fakes for perturbation tests. No network: the model client is a fake."""

from __future__ import annotations

import asyncio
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
        return json.dumps(_reword(fenced_input(user), "(reworded)"))


def fenced_input(user: str) -> Any:
    """The case input between the fence lines of a model operator's user message."""
    lines = user.split("\n")
    assert lines[0].startswith("<<<INPUT ")
    assert lines[-1].startswith("<<<END INPUT ")
    return json.loads("\n".join(lines[1:-1]))


class SlowClient(FakeClient):
    """A FakeClient that sleeps per call and records how many calls were in flight."""

    def __init__(self, delays: dict[str, float]) -> None:
        super().__init__()
        self._delays = delays
        self.in_flight = 0
        self.max_in_flight = 0

    async def complete(
        self,
        model: str,
        system: str,
        user: str,
        *,
        json_schema: dict[str, Any] | None = None,
    ) -> str:
        self.in_flight += 1
        self.max_in_flight = max(self.max_in_flight, self.in_flight)
        try:
            await asyncio.sleep(self._delays.get(fenced_input(user)["text"], 0.0))
            return await super().complete(model, system, user, json_schema=json_schema)
        finally:
            self.in_flight -= 1


@pytest.fixture
def fake_client() -> FakeClient:
    return FakeClient()


@pytest.fixture
def make_client() -> type[FakeClient]:
    return FakeClient


@pytest.fixture
def make_slow_client() -> type[SlowClient]:
    return SlowClient

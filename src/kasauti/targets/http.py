"""The ``http`` target: POST the case input as JSON and read a JSON body.

Header values may reference variables as ``${NAME}``; a name resolves only when
it is listed in ``TargetSpec.env`` and set. Errors never name a header or quote
its value.
"""

from __future__ import annotations

import asyncio
import os
import re

import httpx

from kasauti.models import Case, CaseOutput, TargetSpec
from kasauti.targets.envelope import build_output, elapsed_ms, error_output, now
from kasauti.targets.httpcall import Sleep, post_json

_VAR = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


class HeaderError(ValueError):
    """A header references a variable that is not allowed or not set."""


def resolve_headers(headers: dict[str, str], allowed: list[str]) -> dict[str, str]:
    """Substitute ``${NAME}`` from the environment, for allowed names only."""
    allowed_set = set(allowed)

    def substitute(match: re.Match[str]) -> str:
        name = match.group(1)
        value = os.environ.get(name) if name in allowed_set else None
        if value is None:
            raise HeaderError("a header references a variable that is not in env or is unset")
        return value

    return {key: _VAR.sub(substitute, value) for key, value in headers.items()}


class HttpTarget:
    def __init__(
        self,
        spec: TargetSpec,
        client: httpx.AsyncClient | None = None,
        sleep: Sleep = asyncio.sleep,
    ) -> None:
        self._spec = spec
        self._url = spec.url or ""
        self._owns_client = client is None
        # trust_env=False: proxy and CA variables, and .netrc, must not redirect a request
        # that carries the API key.
        self._client = client or httpx.AsyncClient(trust_env=False)
        self._sleep = sleep

    async def call(self, case: Case, trial: int) -> CaseOutput:
        start = now()
        try:
            headers = resolve_headers(self._spec.headers, self._spec.env)
        except HeaderError as exc:
            return error_output(case, trial, str(exc), elapsed_ms(start))
        result = await post_json(
            self._client,
            self._url,
            case.input,
            headers=headers,
            timeout_s=self._spec.timeout_s,
            retries=self._spec.retries,
            sleep=self._sleep,
        )
        latency = elapsed_ms(start)
        if result.error is not None:
            return error_output(case, trial, result.error, latency)
        return build_output(case, trial, result.body, latency)

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

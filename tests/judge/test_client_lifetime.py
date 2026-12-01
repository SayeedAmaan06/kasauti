"""Client lifetime (aclose, async with) and the network-free endpoint preflight."""

from __future__ import annotations

import httpx
import pytest

from kasauti.clients.litellm_client import LiteLLMClient
from kasauti.clients.openai_compat import OpenAICompatClient, base_url_problems

KEY = "sk-test-SECRET-1234567890"


async def _use_and_fail(client: OpenAICompatClient) -> None:
    async with client as entered:
        assert entered is client
        raise RuntimeError("boom")


async def test_async_with_closes_an_owned_client_even_when_the_body_raises() -> None:
    client = OpenAICompatClient("https://llm.example/v1", KEY)

    with pytest.raises(RuntimeError, match="boom"):
        await _use_and_fail(client)

    assert client.closed is True


async def test_async_with_leaves_a_borrowed_client_open() -> None:
    http = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200)))

    async with OpenAICompatClient("https://llm.example/v1", KEY, http=http):
        pass

    assert http.is_closed is False
    await http.aclose()


async def test_aclose_twice_is_harmless() -> None:
    client = OpenAICompatClient("https://llm.example/v1", KEY)

    await client.aclose()
    await client.aclose()

    assert client.closed is True


async def test_litellm_client_supports_aclose_and_async_with() -> None:
    client = LiteLLMClient(api_key=KEY)

    async with client as entered:
        assert entered is client
    await client.aclose()


def test_base_url_problems_is_empty_for_a_good_url() -> None:
    assert base_url_problems("https://llm.example/v1") == []
    assert base_url_problems("http://localhost:8080/v1") == []


@pytest.mark.parametrize(
    ("url", "fragment"),
    [
        ("http://llm.example/v1", "https"),
        ("ftp://llm.example/v1", "http(s)"),
        ("not a url", "http(s)"),
        ("https://user:pw@llm.example/v1", "credentials"),
        ("https://llm.example/v1?key=x", "query"),
        ("https://llm.example/v1#frag", "fragment"),
        ("https://169.254.169.254/v1", "link-local"),
        ("https://metadata.google.internal/v1", "metadata"),
    ],
)
def test_base_url_problems_names_each_problem_without_the_url(url: str, fragment: str) -> None:
    problems = base_url_problems(url)

    assert len(problems) == 1
    assert fragment in problems[0]
    assert url not in problems[0]


def test_client_constructor_refuses_what_base_url_problems_reports() -> None:
    with pytest.raises(ValueError, match="query"):
        OpenAICompatClient("https://llm.example/v1?key=x", KEY)

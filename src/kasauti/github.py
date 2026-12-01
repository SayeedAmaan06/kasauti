"""Post the report as one sticky PR comment, or write it to the job summary.

The token is only ever placed in a request header. It is never logged, never
put in an exception message and never stored on an object that prints it.

Callers must treat :class:`GitHubError` as "the comment was not posted", never as
a gate verdict: the gate decides from the comparison alone, and a GitHub outage
must not change an exit code from pass to fail or the other way round.
"""

from __future__ import annotations

import asyncio
import logging
import math
import os
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from kasauti.report.budget import GITHUB_BODY_LIMIT

if TYPE_CHECKING:
    import httpx

logger = logging.getLogger("kasauti.github")

API_ROOT = "https://api.github.com"
API_VERSION = "2022-11-28"
PER_PAGE = 100
# Stop paging after this many pages (10,000 comments), so a bad Link header cannot loop.
MAX_PAGES = 100
HTTP_FORBIDDEN = 403
HTTP_TOO_MANY = 429
HTTP_SERVER_ERROR = 500
SUMMARY_ENV = "GITHUB_STEP_SUMMARY"
# Only comments by this login are ever edited; the Actions token posts as it.
DEFAULT_AUTHOR = "github-actions[bot]"
# Attempts in total for one upsert, and the backoff between them.
MAX_ATTEMPTS = 4
BACKOFF_BASE_S = 1.0
BACKOFF_CAP_S = 8.0

Sleep = Callable[[float], Awaitable[None]]

_REPO_PART = re.compile(r"[A-Za-z0-9_.-]+")


class GitHubError(RuntimeError):
    """A GitHub API call failed: the comment was not posted.

    This is never a gate verdict. The message never holds the token.
    """


class _Transient(GitHubError):
    """A 429, a 5xx or a rate-limited 403: worth retrying."""

    def __init__(self, message: str, retry_after: float | None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class _Forbidden(Exception):
    """The token may not comment here (for example a fork's pull request)."""


@dataclass(frozen=True)
class _Api:
    http: httpx.AsyncClient
    # Holds the token: kept out of repr so it can never be printed.
    headers: dict[str, str] = field(repr=False)


# The positional signature is the published contract (AGENTS.md module map).
async def upsert_comment(  # noqa: PLR0917
    repo: str,
    pr: int,
    body: str,
    marker: str,
    token: str,
    http: httpx.AsyncClient,
    *,
    author: str = DEFAULT_AUTHOR,
    sleep: Sleep = asyncio.sleep,
    summary_fallback: bool = True,
) -> None:
    """Edit the comment by ``author`` that starts with ``marker``, or create one.

    A comment carrying the marker by anyone else is ignored, so a pull-request
    author cannot pre-post a marker comment and own the report. ``author`` must be
    the login the token posts as (pass it when the token is not the Actions
    ``GITHUB_TOKEN``), or every run posts a new comment. A 429, a 5xx or a
    rate-limited 403 restarts the whole upsert after a capped backoff (``sleep`` is
    injectable), so a POST that failed after GitHub stored it is found and edited,
    not duplicated. Any other 403 writes ``body`` to the job summary instead and
    returns normally. A caller that writes the job summary itself passes
    ``summary_fallback=False``, so the report does not appear there twice; the 403
    is then only logged.

    Raises:
        GitHubError: the comment was not posted. Callers must report it and carry
            on with the verdict they already have; it is never a gate verdict.
    """
    _validate(repo, pr, body, marker)
    if not author:
        raise ValueError("author must not be empty")
    api = _Api(http, _headers(token))
    try:
        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                await _upsert_once(api, repo, pr, body, marker, author)
                return
            except _Transient as exc:
                if attempt == MAX_ATTEMPTS:
                    raise GitHubError(f"{exc}; gave up after {MAX_ATTEMPTS} attempts") from None
                delay = _backoff(attempt, exc.retry_after)
                logger.warning("%s; retrying in %.1fs", exc, delay)
                await sleep(delay)
    except _Forbidden:
        _on_forbidden(repo, pr, body, summary_fallback=summary_fallback)


def _on_forbidden(repo: str, pr: int, body: str, *, summary_fallback: bool) -> None:
    if not summary_fallback:
        logger.warning("GitHub refused the comment (403) on %s#%d", repo, pr)
        return
    logger.warning("GitHub refused the comment (403) on %s#%d; using the job summary", repo, pr)
    _summary_fallback(body)


def write_step_summary(body: str) -> None:
    """Append ``body`` to the file named by ``GITHUB_STEP_SUMMARY``, if it is set."""
    target = os.environ.get(SUMMARY_ENV)
    if not target:
        logger.debug("%s is not set; not writing a job summary", SUMMARY_ENV)
        return
    text = body if body.endswith("\n") else body + "\n"
    with Path(target).open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def _headers(token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": API_VERSION,
    }


async def _upsert_once(  # noqa: PLR0917
    api: _Api, repo: str, pr: int, body: str, marker: str, author: str
) -> None:
    comment_id = await _find_comment(api, repo, pr, marker, author)
    if comment_id is None:
        await _send(api, "POST", f"{API_ROOT}/repos/{repo}/issues/{pr}/comments", {"body": body})
        logger.info("created the kasauti comment on %s#%d", repo, pr)
    else:
        url = f"{API_ROOT}/repos/{repo}/issues/comments/{comment_id}"
        await _send(api, "PATCH", url, {"body": body})
        logger.info("updated kasauti comment %d on %s#%d", comment_id, repo, pr)


def _backoff(attempt: int, retry_after: float | None) -> float:
    """Exponential backoff, or GitHub's Retry-After, kept within the base and the cap."""
    delay = BACKOFF_BASE_S * 2 ** (attempt - 1) if retry_after is None else retry_after
    return min(max(delay, BACKOFF_BASE_S), BACKOFF_CAP_S)


def _validate(repo: str, pr: int, body: str, marker: str) -> None:
    parts = repo.split("/")
    if len(parts) != 2 or not all(
        _REPO_PART.fullmatch(part) and part not in {".", ".."} for part in parts
    ):
        raise ValueError("repo must look like 'owner/name'")
    if pr < 1:
        raise ValueError("pr must be a positive pull request number")
    if not marker:
        raise ValueError("marker must not be empty")
    if len(body) > GITHUB_BODY_LIMIT:
        raise ValueError(f"comment body is {len(body):,} characters; GitHub allows 65,536")


def _summary_fallback(body: str) -> None:
    try:
        write_step_summary(body)
    except OSError as exc:
        logger.error("could not write the job step summary: %s", type(exc).__name__)


async def _find_comment(api: _Api, repo: str, pr: int, marker: str, author: str) -> int | None:
    url: str | None = f"{API_ROOT}/repos/{repo}/issues/{pr}/comments?per_page={PER_PAGE}"
    for _ in range(MAX_PAGES):
        if url is None:
            return None
        response = await _send(api, "GET", url, None)
        for comment in _comments(response):
            if _is_ours(comment, marker, author):
                return int(comment["id"])
        url = _next_page(response)
    raise GitHubError(f"gave up after {MAX_PAGES} pages of comments on {repo}#{pr}")


def _is_ours(comment: dict[str, Any], marker: str, author: str) -> bool:
    """Written by ``author`` and opening with the marker (a quote elsewhere does not count)."""
    user = comment.get("user")
    login = user.get("login") if isinstance(user, dict) else None
    return login == author and str(comment.get("body") or "").startswith(marker)


def _next_page(response: httpx.Response) -> str | None:
    """The next page from the Link header; refuse any host but the API, which gets the token."""
    url = response.links.get("next", {}).get("url")
    if url is None:
        return None
    if not url.startswith(API_ROOT + "/"):
        raise GitHubError("GitHub sent a next-page link outside the API; not following it")
    return url


def _comments(response: httpx.Response) -> list[dict[str, Any]]:
    try:
        data = response.json()
    except ValueError:
        raise GitHubError("GitHub returned a comment list that is not JSON") from None
    if not isinstance(data, list) or not all(isinstance(c, dict) and "id" in c for c in data):
        raise GitHubError("GitHub returned an unexpected comment list")
    return data


async def _send(api: _Api, method: str, url: str, payload: dict[str, str] | None) -> httpx.Response:
    import httpx  # noqa: PLC0415 - kept off the import path of gate and report

    path = httpx.URL(url).path
    try:
        response = await api.http.request(method, url, headers=api.headers, json=payload)
    except httpx.HTTPError as exc:
        # ``from None``: the original exception holds the request, and with it the headers.
        raise GitHubError(f"{method} {path} failed: {type(exc).__name__}") from None
    status = response.status_code
    if status == HTTP_FORBIDDEN and not _rate_limited(response):
        raise _Forbidden
    if status in {HTTP_FORBIDDEN, HTTP_TOO_MANY} or status >= HTTP_SERVER_ERROR:
        message = f"GitHub returned {status} for {method} {path}"
        raise _Transient(message, _retry_after(response))
    if response.is_error:
        raise GitHubError(f"GitHub returned {status} for {method} {path}")
    return response


def _rate_limited(response: httpx.Response) -> bool:
    """A 403 that is GitHub's (secondary) rate limit rather than a refusal to comment."""
    headers = response.headers
    return "retry-after" in headers or headers.get("x-ratelimit-remaining") == "0"


def _retry_after(response: httpx.Response) -> float | None:
    """Seconds from a numeric Retry-After header, or None when absent or not a number."""
    raw = response.headers.get("retry-after")
    if raw is None:
        return None
    try:
        seconds = float(raw)
    except ValueError:
        seconds = math.nan
    if not math.isfinite(seconds):
        logger.debug("ignoring a Retry-After header that is not a number of seconds")
        return None
    return seconds

"""Post the report as one sticky PR comment, or write it to the job summary.

The token is only ever placed in a request header. It is never logged, never
put in an exception message and never stored on an object.
"""

from __future__ import annotations

import logging
import os
import re
from pathlib import Path
from typing import Any

import httpx

logger = logging.getLogger("kasauti.github")

API_ROOT = "https://api.github.com"
API_VERSION = "2022-11-28"
GITHUB_BODY_LIMIT = 65_536
PER_PAGE = 100
# Stop paging after this many pages (10,000 comments), so a bad Link header cannot loop.
MAX_PAGES = 100
HTTP_FORBIDDEN = 403
SUMMARY_ENV = "GITHUB_STEP_SUMMARY"

_REPO_PART = re.compile(r"[A-Za-z0-9_.-]+")


class GitHubError(RuntimeError):
    """A GitHub API call failed. The message never holds the token."""


class _Forbidden(Exception):
    """The token may not comment here (for example a fork's pull request)."""


# The positional signature is the published contract (AGENTS.md module map).
async def upsert_comment(  # noqa: PLR0917
    repo: str, pr: int, body: str, marker: str, token: str, http: httpx.AsyncClient
) -> None:
    """Edit the comment carrying ``marker`` on ``repo`` PR ``pr``, or create it.

    A 403 writes ``body`` to the job summary instead and returns normally.
    """
    _validate(repo, pr, body, marker)
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": API_VERSION,
    }
    try:
        comment_id = await _find_comment(repo, pr, marker, headers, http)
        if comment_id is None:
            url = f"{API_ROOT}/repos/{repo}/issues/{pr}/comments"
            await _send(http, "POST", url, headers, {"body": body})
            logger.info("created the kasauti comment on %s#%d", repo, pr)
        else:
            url = f"{API_ROOT}/repos/{repo}/issues/comments/{comment_id}"
            await _send(http, "PATCH", url, headers, {"body": body})
            logger.info("updated kasauti comment %d on %s#%d", comment_id, repo, pr)
    except _Forbidden:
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


async def _find_comment(
    repo: str, pr: int, marker: str, headers: dict[str, str], http: httpx.AsyncClient
) -> int | None:
    url: str | None = f"{API_ROOT}/repos/{repo}/issues/{pr}/comments?per_page={PER_PAGE}"
    for _ in range(MAX_PAGES):
        if url is None:
            return None
        response = await _send(http, "GET", url, headers, None)
        for comment in _comments(response):
            # The marker must open the comment, so a quote of it elsewhere does not match.
            if str(comment.get("body") or "").startswith(marker):
                return int(comment["id"])
        url = _next_page(response)
    raise GitHubError(f"gave up after {MAX_PAGES} pages of comments on {repo}#{pr}")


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


async def _send(
    http: httpx.AsyncClient,
    method: str,
    url: str,
    headers: dict[str, str],
    payload: dict[str, str] | None,
) -> httpx.Response:
    path = httpx.URL(url).path
    try:
        response = await http.request(method, url, headers=headers, json=payload)
    except httpx.HTTPError as exc:
        # ``from None``: the original exception holds the request, and with it the headers.
        raise GitHubError(f"{method} {path} failed: {type(exc).__name__}") from None
    if response.status_code == HTTP_FORBIDDEN:
        raise _Forbidden
    if response.is_error:
        raise GitHubError(f"GitHub returned {response.status_code} for {method} {path}")
    return response

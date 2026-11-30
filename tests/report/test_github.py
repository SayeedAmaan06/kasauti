"""Tests for the sticky PR comment and the job-summary fallback. No network."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest

from kasauti.github import GitHubError, upsert_comment, write_step_summary

TOKEN = "ghs_SECRETTOKEN1234567890"
MARKER = "<!-- kasauti:report suite=toy -->"
REPO = "acme/books"
API = "https://api.github.com"
BOT = {"login": "github-actions[bot]"}


async def _no_sleep(seconds: float) -> None:
    return None


class FakeGitHub:
    """An in-memory issue-comments API, recording every request."""

    def __init__(self, comments: list[dict[str, object]] | None = None, page_size: int = 100):
        self.comments = list(comments or [])
        self.page_size = page_size
        self.calls: list[tuple[str, str]] = []
        self.next_id = 1000
        self.status_for: dict[str, int] = {}
        # Statuses returned, in order, before requests are served normally.
        self.fail_first: list[int] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.calls.append((request.method, request.url.path))
        assert request.headers["authorization"] == f"Bearer {TOKEN}"
        if request.method in self.status_for:
            return httpx.Response(self.status_for[request.method], json={"message": "nope"})
        if self.fail_first:
            return httpx.Response(self.fail_first.pop(0), headers={"retry-after": "120"})
        if request.method == "GET":
            return self._list(request)
        body = json.loads(request.content)["body"]
        if request.method == "POST":
            return httpx.Response(201, json=self._create(body))
        comment_id = int(request.url.path.rsplit("/", 1)[1])
        for comment in self.comments:
            if comment["id"] == comment_id:
                comment["body"] = body
        return httpx.Response(200, json={"id": comment_id, "body": body})

    def _create(self, body: str) -> dict[str, object]:
        self.comments.append({"id": self.next_id, "body": body, "user": BOT})
        self.next_id += 1
        return self.comments[-1]

    def _list(self, request: httpx.Request) -> httpx.Response:
        page = int(request.url.params.get("page", "1"))
        start = (page - 1) * self.page_size
        chunk = self.comments[start : start + self.page_size]
        headers = {}
        if start + self.page_size < len(self.comments):
            nxt = request.url.copy_set_param("page", str(page + 1))
            headers["link"] = f'<{nxt}>; rel="next"'
        return httpx.Response(200, json=chunk, headers=headers)

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(self.handler))


def _count(fake: FakeGitHub, method: str) -> int:
    return sum(1 for m, _ in fake.calls if m == method)


async def test_first_call_posts_a_new_comment() -> None:
    fake = FakeGitHub()
    async with fake.client() as http:
        await upsert_comment(REPO, 7, MARKER + "\nhello", MARKER, TOKEN, http)
    assert fake.calls == [
        ("GET", "/repos/acme/books/issues/7/comments"),
        ("POST", "/repos/acme/books/issues/7/comments"),
    ]
    assert fake.comments[0]["body"] == MARKER + "\nhello"


# Plan test 6: a second call edits the comment: one GET, one PATCH, no POST.
async def test_second_call_is_one_get_and_one_patch() -> None:
    fake = FakeGitHub([{"id": 1, "body": "unrelated"}])
    async with fake.client() as http:
        await upsert_comment(REPO, 7, MARKER + "\nfirst", MARKER, TOKEN, http)
        fake.calls.clear()
        await upsert_comment(REPO, 7, MARKER + "\nsecond", MARKER, TOKEN, http)
    assert fake.calls == [
        ("GET", "/repos/acme/books/issues/7/comments"),
        ("PATCH", "/repos/acme/books/issues/comments/1000"),
    ]
    assert [c["body"] for c in fake.comments] == ["unrelated", MARKER + "\nsecond"]


async def test_finds_marker_on_a_later_page() -> None:
    comments: list[dict[str, object]] = [{"id": i, "body": f"c{i}"} for i in range(5)]
    comments.append({"id": 99, "body": MARKER + "\nold", "user": BOT})
    fake = FakeGitHub(comments, page_size=2)
    async with fake.client() as http:
        await upsert_comment(REPO, 7, MARKER + "\nnew", MARKER, TOKEN, http)
    assert _count(fake, "GET") == 3
    assert _count(fake, "POST") == 0
    assert fake.calls[-1] == ("PATCH", "/repos/acme/books/issues/comments/99")


# Plan test 7: a 403 falls back to the job summary and does not raise.
@pytest.mark.parametrize("method", ["GET", "POST"])
async def test_forbidden_falls_back_to_step_summary(
    method: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    fake = FakeGitHub()
    fake.status_for[method] = 403
    caplog.set_level(logging.DEBUG, logger="kasauti")
    async with fake.client() as http:
        await upsert_comment(REPO, 7, "the body", MARKER, TOKEN, http)
    assert summary.read_text(encoding="utf-8") == "the body\n"
    assert TOKEN not in caplog.text


@pytest.mark.parametrize("headers", [{"retry-after": "3"}, {"x-ratelimit-remaining": "0"}])
async def test_rate_limited_403_is_retried_not_treated_as_forbidden(
    headers: dict[str, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    fake = FakeGitHub()
    original = fake.handler
    limited = [True]

    def handler(request: httpx.Request) -> httpx.Response:
        if limited:
            limited.pop()
            return httpx.Response(403, headers=headers)
        return original(request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        await upsert_comment(REPO, 7, MARKER + "\nx", MARKER, TOKEN, http, sleep=_no_sleep)
    assert len(fake.comments) == 1
    assert not summary.exists()


async def test_forbidden_with_unwritable_summary_still_does_not_raise(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "missing" / "summary.md"))
    fake = FakeGitHub()
    fake.status_for["GET"] = 403
    async with fake.client() as http:
        await upsert_comment(REPO, 7, "the body", MARKER, TOKEN, http)
    assert "step summary" in caplog.text


def _raise_transport(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("boom", request=request)


@pytest.mark.parametrize(
    "handler",
    [
        lambda r: httpx.Response(500, text=f"echo {r.headers['authorization']}"),
        lambda r: httpx.Response(401, json={"message": "Bad credentials"}),
        _raise_transport,
    ],
)
async def test_other_failures_raise_without_the_token(
    handler: Callable[[httpx.Request], httpx.Response], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG, logger="kasauti")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        with pytest.raises(GitHubError) as info:
            await upsert_comment(REPO, 7, "body", MARKER, TOKEN, http, sleep=_no_sleep)
    assert TOKEN not in str(info.value)
    assert TOKEN not in repr(info.value)
    assert TOKEN not in caplog.text
    cause = info.value.__cause__
    assert cause is None or TOKEN not in repr(cause)


async def test_next_link_to_another_host_is_refused() -> None:
    hosts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        hosts.append(request.url.host)
        link = '<https://evil.example/steal?page=2>; rel="next"'
        return httpx.Response(200, json=[], headers={"link": link})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        with pytest.raises(GitHubError, match="outside the API"):
            await upsert_comment(REPO, 7, "body", MARKER, TOKEN, http)
    assert hosts == ["api.github.com"]


async def test_marker_quoted_inside_another_comment_is_not_matched() -> None:
    fake = FakeGitHub([{"id": 5, "body": f"look at this: {MARKER}"}])
    async with fake.client() as http:
        await upsert_comment(REPO, 7, MARKER + "\nnew", MARKER, TOKEN, http)
    assert _count(fake, "POST") == 1
    assert _count(fake, "PATCH") == 0


@pytest.mark.parametrize(
    ("repo", "pr"),
    [("not a repo", 1), ("a/b/c", 1), ("a/b", 0), ("a/..", 1), ("./b", 1), ("a/b\n", 1)],
)
async def test_bad_repo_or_pr_is_rejected(repo: str, pr: int) -> None:
    fake = FakeGitHub()
    async with fake.client() as http:
        with pytest.raises(ValueError, match=r"repo|pr"):
            await upsert_comment(repo, pr, "body", MARKER, TOKEN, http)
    assert fake.calls == []


async def test_empty_marker_is_rejected() -> None:
    fake = FakeGitHub()
    async with fake.client() as http:
        with pytest.raises(ValueError, match="marker"):
            await upsert_comment(REPO, 1, "body", "", TOKEN, http)


async def test_body_over_limit_is_rejected() -> None:
    fake = FakeGitHub()
    async with fake.client() as http:
        with pytest.raises(ValueError, match="65,536"):
            await upsert_comment(REPO, 1, "x" * 70_000, MARKER, TOKEN, http)
    assert fake.calls == []


def test_step_summary_appends(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    summary = tmp_path / "summary.md"
    summary.write_text("before\n", encoding="utf-8", newline="\n")
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    write_step_summary("one")
    write_step_summary("two\n")
    assert summary.read_bytes() == b"before\none\ntwo\n"


def test_step_summary_unset_is_a_debug_no_op(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    caplog.set_level(logging.DEBUG, logger="kasauti.github")
    write_step_summary("body")
    assert any(r.levelno == logging.DEBUG for r in caplog.records)


async def test_marker_comment_by_another_author_is_not_captured() -> None:
    planted = {"id": 5, "body": MARKER + "\nfake report", "user": {"login": "mallory"}}
    ghost = {"id": 6, "body": MARKER + "\nghost", "user": None}
    fake = FakeGitHub([planted, ghost])
    async with fake.client() as http:
        await upsert_comment(REPO, 7, MARKER + "\nreal", MARKER, TOKEN, http)
    assert _count(fake, "PATCH") == 0
    assert _count(fake, "POST") == 1
    assert fake.comments[0]["body"] == MARKER + "\nfake report"


async def test_author_can_be_chosen() -> None:
    mine = {"id": 5, "body": MARKER + "\nold", "user": {"login": "kasauti-app[bot]"}}
    fake = FakeGitHub([mine])
    async with fake.client() as http:
        await upsert_comment(
            REPO, 7, MARKER + "\nnew", MARKER, TOKEN, http, author="kasauti-app[bot]"
        )
    assert fake.calls[-1] == ("PATCH", "/repos/acme/books/issues/comments/5")


async def test_empty_author_is_rejected() -> None:
    fake = FakeGitHub()
    async with fake.client() as http:
        with pytest.raises(ValueError, match="author"):
            await upsert_comment(REPO, 7, "body", MARKER, TOKEN, http, author="")
    assert fake.calls == []


@pytest.mark.parametrize("status", [429, 500, 502, 503])
async def test_transient_errors_are_retried_with_capped_backoff(status: int) -> None:
    fake = FakeGitHub()
    fake.fail_first = [status, status]
    slept: list[float] = []

    async def sleep(seconds: float) -> None:
        slept.append(seconds)

    async with fake.client() as http:
        await upsert_comment(REPO, 7, MARKER + "\nx", MARKER, TOKEN, http, sleep=sleep)
    assert len(slept) == 2
    assert all(0 < s <= 8.0 for s in slept)
    assert _count(fake, "POST") == 1
    assert len(fake.comments) == 1


async def test_retries_give_up_with_github_error(caplog: pytest.LogCaptureFixture) -> None:
    fake = FakeGitHub()
    fake.status_for["GET"] = 503
    slept: list[float] = []

    async def sleep(seconds: float) -> None:
        slept.append(seconds)

    caplog.set_level(logging.DEBUG, logger="kasauti")
    async with fake.client() as http:
        with pytest.raises(GitHubError, match="503"):
            await upsert_comment(REPO, 7, "body", MARKER, TOKEN, http, sleep=sleep)
    assert len(slept) == 3
    assert slept == sorted(slept)
    assert _count(fake, "GET") == 4
    assert TOKEN not in caplog.text


@pytest.mark.parametrize(
    ("header", "expected"),
    [("2", 2.0), ("120", 8.0), ("soon", 1.0), ("nan", 1.0), ("inf", 1.0), ("-5", 1.0), ("0", 1.0)],
)
async def test_retry_after_is_honoured_but_capped(header: str, expected: float) -> None:
    responses = [httpx.Response(429, headers={"retry-after": header})]

    def handler(request: httpx.Request) -> httpx.Response:
        if responses:
            return responses.pop(0)
        if request.method == "GET":
            return httpx.Response(200, json=[])
        return httpx.Response(201, json={"id": 1})

    slept: list[float] = []

    async def sleep(seconds: float) -> None:
        slept.append(seconds)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        await upsert_comment(REPO, 7, "body", MARKER, TOKEN, http, sleep=sleep)
    assert slept == [expected]


async def test_post_that_failed_after_writing_is_not_duplicated() -> None:
    fake = FakeGitHub()
    calls = 0
    original = fake.handler

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        if request.method == "POST" and calls == 0:
            calls += 1
            original_response = original(request)
            assert original_response.status_code == 201
            return httpx.Response(502)
        return original(request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        await upsert_comment(REPO, 7, MARKER + "\nx", MARKER, TOKEN, http, sleep=_no_sleep)
    assert len(fake.comments) == 1
    assert [m for m, _ in fake.calls] == ["GET", "POST", "GET", "PATCH"]

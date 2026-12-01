"""``kasauti comment``: posts the sticky comment from report.md, and only that."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
from typer.testing import CliRunner, Result

from kasauti import commands_comment
from kasauti.ci import CiOptions, _comment
from kasauti.cli import app
from kasauti.github import GitHubError

TOKEN = "ghs_secret_value_for_test"


def _invoke(*args: str) -> Result:
    return CliRunner().invoke(app, list(args), catch_exceptions=False)


@pytest.fixture
def report(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "report.md"
    path.write_text("## Kasauti: pass\n", encoding="utf-8")
    monkeypatch.setenv("GITHUB_REPOSITORY", "owner/repo")
    monkeypatch.setenv("GITHUB_TOKEN", TOKEN)
    return path


def test_comment_posts_the_report_with_the_marker(
    report: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    posted: dict[str, object] = {}

    async def fake(
        repo: str, pr: int, body: str, marker: str, token: str, http: object, **kw: object
    ) -> None:
        posted.update(repo=repo, pr=pr, body=body, marker=marker, token=token, **kw)

    monkeypatch.setattr(commands_comment, "upsert_comment", fake)

    result = _invoke(
        "comment",
        "--report",
        str(report),
        "--suite",
        "toy",
        "--pr",
        "7",
        "--comment-author",
        "my-bot",
    )

    assert result.exit_code == 0, result.stderr
    assert posted["repo"] == "owner/repo"
    assert posted["pr"] == 7
    assert posted["token"] == TOKEN
    assert posted["author"] == "my-bot"
    assert "kasauti:report" in str(posted["marker"])
    assert "Kasauti: pass" in str(posted["body"])
    assert TOKEN not in result.stdout + result.stderr


@pytest.mark.parametrize(
    "exc",
    [
        GitHubError("GitHub returned HTTP 500"),
        httpx.InvalidURL("bad"),
        RuntimeError("Event loop is closed"),
        ValueError("pr must be positive"),
    ],
)
def test_any_posting_failure_is_a_warning_and_exit_0(
    report: Path, monkeypatch: pytest.MonkeyPatch, exc: Exception
) -> None:
    async def broken(*_a: object, **_k: object) -> None:
        raise exc

    monkeypatch.setattr(commands_comment, "upsert_comment", broken)

    result = _invoke("comment", "--report", str(report), "--suite", "toy", "--pr", "7")

    assert result.exit_code == 0
    assert result.stderr.startswith("kasauti: warning: comment not posted:")
    assert result.stderr.count("\n") == 1
    assert TOKEN not in result.stderr


def test_a_missing_report_is_a_warning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, report: Path
) -> None:
    result = _invoke("comment", "--report", str(tmp_path / "nope.md"), "--suite", "t", "--pr", "1")

    assert result.exit_code == 0
    assert "kasauti: warning: comment not posted:" in result.stderr


def test_a_missing_token_is_a_warning(report: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GITHUB_TOKEN")

    result = _invoke("comment", "--report", str(report), "--suite", "toy", "--pr", "7")

    assert result.exit_code == 0
    assert "GITHUB_TOKEN not set" in result.stderr


def test_comment_reads_no_run_file(report: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake(*_a: object, **_k: object) -> None:
        return None

    def no_runs(*_a: object, **_k: object) -> None:
        raise AssertionError("kasauti comment read a run file")

    monkeypatch.setattr(commands_comment, "upsert_comment", fake)
    # Every run and comparison file is read through files.read_model.
    monkeypatch.setattr("kasauti.files.read_model", no_runs)

    result = _invoke("comment", "--report", str(report), "--suite", "toy", "--pr", "7")

    assert result.exit_code == 0


@pytest.mark.parametrize("exc", [httpx.InvalidURL("bad"), RuntimeError("loop")])
def test_ci_comment_errors_are_warnings(monkeypatch: pytest.MonkeyPatch, exc: Exception) -> None:
    async def broken(*_a: object, **_k: object) -> None:
        raise exc

    monkeypatch.setattr(commands_comment, "upsert_comment", broken)
    monkeypatch.setenv("GITHUB_REPOSITORY", "o/r")

    warnings = _comment("body", "toy", "tok", CiOptions(comment=True, pr=3))

    assert warnings == [f"comment not posted: {type(exc).__name__}"]


def _forbidden_http(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every GitHub call answers 403, as for a fork's read-only token."""

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"message": "Resource not accessible by integration"})

    real = httpx.AsyncClient

    def client(**kwargs: object) -> httpx.AsyncClient:
        return real(transport=httpx.MockTransport(handler), **kwargs)  # type: ignore[arg-type]

    # commands_comment imports httpx when it posts; patching the module patches that.
    monkeypatch.setattr(httpx, "AsyncClient", client)


def test_comment_on_403_never_writes_the_job_summary(
    report: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    _forbidden_http(monkeypatch)

    result = _invoke("comment", "--report", str(report), "--suite", "toy", "--pr", "7")

    assert result.exit_code == 0
    assert "403" in result.stderr
    assert not summary.exists()


def test_ci_comment_on_403_does_not_write_the_summary_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    monkeypatch.setenv("GITHUB_REPOSITORY", "o/r")
    _forbidden_http(monkeypatch)

    _comment("body", "toy", "tok", CiOptions(comment=True, pr=3))

    assert not summary.exists()


def test_comment_help_says_it_never_writes_the_summary() -> None:
    result = _invoke("comment", "--help")

    assert "never writes the job summary" in " ".join(result.stdout.split())

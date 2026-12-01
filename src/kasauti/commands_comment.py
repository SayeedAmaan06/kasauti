"""``kasauti comment``: post or update the sticky pull-request comment from ``report.md``.

This is the only step that holds ``GITHUB_TOKEN`` in the Action: ``kasauti ci`` runs
with ``--no-comment``, so no target code ever shares a process with the token. The
command reads the report file and nothing else (no run file, no config), and a
comment that cannot be posted is a warning with exit code 0: the gate step already
set the job's verdict and wrote the job summary, so this command never writes it.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import TYPE_CHECKING, Annotated

import typer

from kasauti.commands_base import guarded, warning_line
from kasauti.models import Verdict
from kasauti.report.markdown import marker_for

if TYPE_CHECKING:
    import httpx

logger = logging.getLogger("kasauti.commands_comment")

TOKEN_ENV = "GITHUB_TOKEN"  # noqa: S105 - a variable name, not a secret
REPO_ENV = "GITHUB_REPOSITORY"
# Far above GitHub's own comment limit; a bigger file is not a Kasauti report.
MAX_REPORT_BYTES = 1024 * 1024
COMMENT_TIMEOUT_S = 30.0
# Bounds the whole upsert (pages of comments, retries), not just one request.
COMMENT_TOTAL_TIMEOUT_S = 300.0
NOT_POSTED = "comment not posted"


async def upsert_comment(  # noqa: PLR0917 - mirrors kasauti.github.upsert_comment
    repo: str,
    pr: int,
    body: str,
    marker: str,
    token: str,
    http: httpx.AsyncClient,
    *,
    author: str,
    summary_fallback: bool,
) -> None:
    """``kasauti.github.upsert_comment``, imported on first use.

    Every command imports this module, and the comment client brings asyncio with it,
    so it is loaded only when a comment is posted. Tests replace this function.
    """
    from kasauti.github import upsert_comment as upsert  # noqa: PLC0415

    await upsert(
        repo, pr, body, marker, token, http, author=author, summary_fallback=summary_fallback
    )


async def _post(
    repo: str, pr: int, body: str, *, marker: str, token: str, author: str | None
) -> None:
    # The job summary is the gate step's to write (``kasauti ci`` writes it before any
    # comment), so a 403 here never writes it a second time. httpx is imported here so
    # the other commands, which import this module, do not load it.
    import httpx  # noqa: PLC0415

    from kasauti.github import DEFAULT_AUTHOR  # noqa: PLC0415

    async with httpx.AsyncClient(trust_env=False, timeout=COMMENT_TIMEOUT_S) as http:
        await upsert_comment(
            repo,
            pr,
            body,
            marker,
            token,
            http,
            author=author or DEFAULT_AUTHOR,
            summary_fallback=False,
        )


def post_comment(
    body: str, suite: str, *, pr: int | None, token: str | None, author: str | None
) -> list[str]:
    """Upsert the sticky comment; every failure comes back as a warning, never raised."""
    repo = os.environ.get(REPO_ENV, "")
    if not repo or not token or pr is None:
        given = ((REPO_ENV, repo), (TOKEN_ENV, token), ("--pr", pr))
        missing = [name for name, value in given if not value]
        return [f"{NOT_POSTED}: {', '.join(missing)} not set"]
    # Kept off the start-up path of the other commands, which all import this module.
    import asyncio  # noqa: PLC0415

    from kasauti.github import GitHubError  # noqa: PLC0415

    try:
        posting = _post(repo, pr, body, marker=marker_for(suite), token=token, author=author)
        asyncio.run(asyncio.wait_for(posting, COMMENT_TOTAL_TIMEOUT_S))
    except Exception as exc:  # any failure: the verdict is already decided elsewhere
        logger.debug("comment failed: %s", type(exc).__name__)
        # GitHubError text is written to be shown (status and reason, no token).
        shown = str(exc) if isinstance(exc, GitHubError) else type(exc).__name__
        return [f"{NOT_POSTED}: {shown}"]
    return []


def _read_report(path: Path) -> str:
    """The report text. Raises ``ValueError`` or ``OSError`` with a value-free message."""
    if path.stat().st_size > MAX_REPORT_BYTES:
        raise ValueError(f"{path} is larger than {MAX_REPORT_BYTES} bytes")
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        raise ValueError(f"{path} is not UTF-8 text") from None


@guarded
def comment(
    *,
    report: Annotated[Path, typer.Option("--report", help="report.md written by kasauti ci.")],
    suite: Annotated[str, typer.Option("--suite", help="Suite name, for the comment marker.")],
    pr: Annotated[int, typer.Option("--pr", min=1, help="Pull request number.")],
    comment_author: Annotated[
        str | None, typer.Option("--comment-author", help="Login the token posts as.")
    ] = None,
    config: Annotated[
        Path, typer.Option("--config", help="Accepted for symmetry; not read.")
    ] = Path("kasauti.yaml"),
) -> None:
    """Post or update the sticky comment from report.md. Exit 0 even when it cannot.

    It never writes the job summary: the gate step (kasauti ci) already wrote it, so a
    comment refused with HTTP 403 is only a warning here.
    """
    try:
        body = _read_report(report)
    except (OSError, ValueError) as exc:
        shown = str(exc) if isinstance(exc, ValueError) else f"cannot read {report}"
        warning_line(f"{NOT_POSTED}: {shown} ({type(exc).__name__})")
        return
    token = os.environ.get(TOKEN_ENV)
    for warning in post_comment(body, suite, pr=pr, token=token, author=comment_author):
        warning_line(warning)


_ANNOTATIONS = {"warn": "warning", "fail": "error", "error": "error"}


def _escape_command_data(text: str) -> str:
    """Escape text for a GitHub workflow command's message part."""
    return text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def workflow_annotation(verdict: Verdict) -> str | None:
    """A ``::warning`` or ``::error`` line for a non-pass verdict, so it shows in the run UI."""
    command = _ANNOTATIONS.get(verdict.status)
    if command is None:
        return None
    first = verdict.reasons[0] if verdict.reasons else verdict.status
    return f"::{command} title=Kasauti::{_escape_command_data(first)}"


def write_verdict_output(path: str | None, status: str) -> list[str]:
    """Append ``verdict=<status>`` to the step's output file, when there is one."""
    if not path:
        return []
    try:
        with Path(path).open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(f"verdict={status}\n")
    except OSError as exc:
        return [f"verdict output not written: {type(exc).__name__}"]
    return []


def register(app: typer.Typer) -> None:
    app.command()(comment)

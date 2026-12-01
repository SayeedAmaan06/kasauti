"""docs/ci.md: the caller snippet works against gate.yml and the doc covers the rules."""

from __future__ import annotations

import re

import yaml
from action_helpers import GATE, ROOT, load, triggers

DOC = ROOT / "docs" / "ci.md"


def _snippet() -> str:
    text = DOC.read_text(encoding="utf-8")
    match = re.search(r"```yaml\n(.*?)```", text, re.DOTALL)
    assert match, "docs/ci.md has no yaml snippet"
    return match.group(1)


def test_caller_snippet_is_about_ten_lines() -> None:
    lines = [ln for ln in _snippet().splitlines() if ln.strip()]
    assert len(lines) <= 14


def test_caller_snippet_matches_gate_inputs_and_secrets() -> None:
    doc = yaml.safe_load(_snippet())
    (job,) = doc["jobs"].values()
    assert job["uses"].split("@")[0].endswith("/.github/workflows/gate.yml")
    call = triggers(load(GATE))["workflow_call"]
    assert set(job["with"]) <= set(call["inputs"])
    assert set(job.get("secrets", {})) <= set(call["secrets"])
    assert job.get("secrets") != "inherit"
    assert job["permissions"] == {"contents": "read", "pull-requests": "write"}
    assert "pull_request_target" not in _snippet()


def test_doc_covers_fork_cache_secrets_and_permissions() -> None:
    text = DOC.read_text(encoding="utf-8").lower()
    for phrase in (
        "--replay",
        "fork",
        "fingerprint",
        "restore",
        "never written by forks",
        "secrets",
        "pull-requests: write",
        "holdout",
    ):
        assert phrase in text, phrase


def test_doc_matches_the_hardened_layout() -> None:
    text = " ".join(DOC.read_text(encoding="utf-8").split()).lower()
    for phrase in (
        # The gate runs without the token; a separate step comments.
        "--no-comment",
        "kasauti comment --report",
        "only step given `github_token`",
        "never changes the job's result",
        # Forks are advisory; binding needs a base-repository required workflow.
        "advisory",
        "ruleset",
        "required workflow",
        # Dependabot and forks get empty secrets.
        "dependabot",
        # Environment check around setup-command.
        "deny list",
        "https_proxy",
        "ld_preload",
        # Hashed installs.
        "--require-hashes",
        "--no-deps",
        # Artifact contents.
        "trace.args",
        "model outputs",
        # Release.
        "required reviewers",
        "repository setting",
        "attest",
        "bill of materials",
    ):
        assert phrase in text, phrase

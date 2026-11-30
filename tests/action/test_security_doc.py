"""SECURITY.md states the trust model AGENTS.md decides, and no protection the code lacks."""

from __future__ import annotations

import re

import pytest
from action_helpers import ROOT

DOC = ROOT / "SECURITY.md"


def _text() -> str:
    return re.sub(r"\s+", " ", DOC.read_text(encoding="utf-8")).lower()


def _headings() -> list[str]:
    lines = DOC.read_text(encoding="utf-8").splitlines()
    return [ln.lstrip("#").strip().lower() for ln in lines if ln.startswith("#")]


@pytest.mark.parametrize(
    "heading",
    [
        "reporting a vulnerability",
        "trust model",
        "same-repository pull requests",
        "fork pull requests are advisory",
        "making the gate binding",
        "the environment allowlist",
        "code that runs inside kasauti",
        "artifacts hold case data",
        "the fingerprint decides what counts as a change",
        "background processes",
        "the comment token",
        "dependabot",
        "installs",
        "releases",
    ],
)
def test_security_md_has_each_section(heading: str) -> None:
    assert any(heading in h for h in _headings()), heading


@pytest.mark.parametrize(
    "phrase",
    [
        # Same-repository pull requests are trusted with the job's secrets.
        "trusted with the job's secrets",
        # Forks: advisory, because a fork edits its own workflow; binding needs a ruleset.
        "advisory",
        "runs the workflow file from the fork",
        "required workflow",
        "ruleset",
        # The allowlist guards against accidents and is read from an editable config.
        "guard against accidental leaks",
        "the pull request can edit",
        # python targets and custom checks run in-process.
        "`python` targets and `custom` checks run inside the kasauti process",
        # Artifacts hold outputs and prompts.
        "trace.args",
        "model outputs",
        "private repository",
        "replayed outputs",
        # Fingerprint scope.
        "no behaviour files changed",
        "`fingerprint` globs",
        # Background processes keep secrets.
        "keep the allowlisted secrets",
        # Release attests and what it does not.
        "attests build provenance",
        "does not attest",
        "required reviewers",
        # The token and the guards' nature.
        "never holds the comment token",
        "defence in depth, not a sandbox",
    ],
)
def test_security_md_states_each_point(phrase: str) -> None:
    assert phrase in _text(), phrase


@pytest.mark.parametrize(
    "overclaim",
    [
        # A target sees only its env list, but a `python` target runs in-process: never absolute.
        "nothing else from the ci environment",
        "fork code never runs with",
        "keep the keys and the case data in place",
        "fork pull requests run from cache only.",
    ],
)
def test_security_md_makes_no_overclaim(overclaim: str) -> None:
    assert overclaim not in _text(), overclaim

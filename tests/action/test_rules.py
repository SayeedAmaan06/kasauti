"""Rules every file B3 owns must meet: no expression in a script, pinned actions."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from action_helpers import EXPRESSION, OWNED, load, steps_of

PINNED = re.compile(r"^[\w.-]+/[\w./-]+@[0-9a-f]{40}\s+#\s*v\S+$")
USES = re.compile(r"^\s*(?:-\s*)?uses:\s*(.+?)\s*$")


@pytest.mark.parametrize("path", OWNED, ids=lambda p: p.name)
def test_file_exists(path: Path) -> None:
    assert path.is_file()


@pytest.mark.parametrize("path", OWNED, ids=lambda p: p.name)
def test_no_expression_is_interpolated_into_a_script(path: Path) -> None:
    """Inputs, event fields and secrets reach shell only through ``env:``."""
    offenders = [
        f"{job}: {step.get('name', step.get('id'))}"
        for job, step in steps_of(load(path))
        if "run" in step and EXPRESSION.search(step["run"])
    ]
    assert offenders == []


@pytest.mark.parametrize("path", OWNED, ids=lambda p: p.name)
def test_every_remote_uses_is_pinned_by_sha_with_tag(path: Path) -> None:
    lines = path.read_text(encoding="utf-8").splitlines()
    uses = [m.group(1) for line in lines if (m := USES.match(line))]
    remote = [u for u in uses if not u.startswith("./")]
    assert [u for u in remote if not PINNED.match(u)] == []


@pytest.mark.parametrize("path", OWNED, ids=lambda p: p.name)
def test_no_pull_request_target_and_no_write_all(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    assert "pull_request_target" not in text
    assert "write-all" not in text


@pytest.mark.parametrize("path", OWNED, ids=lambda p: p.name)
def test_checkouts_never_persist_credentials(path: Path) -> None:
    for job, step in steps_of(load(path)):
        if str(step.get("uses", "")).startswith("actions/checkout@"):
            assert (step.get("with") or {}).get("persist-credentials") is False, job


@pytest.mark.parametrize("path", OWNED, ids=lambda p: p.name)
def test_secrets_only_appear_in_env_blocks(path: Path) -> None:
    for job, step in steps_of(load(path)):
        for key, value in step.items():
            if key in ("env", "run"):
                continue
            assert "secrets." not in str(value), f"{job}: {key}"

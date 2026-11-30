"""Repository hardening: pinned actions, least privilege, no pull_request_target."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
GITHUB = ROOT / ".github"
WORKFLOWS = sorted((GITHUB / "workflows").glob("*.y*ml"))
YAML_FILES = sorted([*GITHUB.rglob("*.yml"), *GITHUB.rglob("*.yaml")])
# A remote action or reusable workflow pinned by a 40-hex commit with the tag in a comment.
PINNED = re.compile(r"^[\w.-]+/[\w./-]+@[0-9a-f]{40}\s+#\s*\S+")
TODO = re.compile(r"#\s*TODO pin\b")
USES = re.compile(r"^\s*(?:-\s*)?uses:\s*(.+?)\s*$")
TRIGGER = re.compile(r"\bpull_request_target\b")


def _load(path: Path) -> dict[Any, Any]:
    with path.open(encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    assert isinstance(data, dict), path
    return data


def _triggers(doc: dict[Any, Any]) -> Any:
    # PyYAML (YAML 1.1) reads a bare `on` key as the boolean True.
    return doc.get("on", doc.get(True))


def _uses_lines(path: Path) -> list[str]:
    lines = path.read_text(encoding="utf-8").splitlines()
    return [m.group(1) for line in lines if (m := USES.match(line))]


def test_there_are_workflows() -> None:
    names = {p.name for p in WORKFLOWS}
    for wanted in ("ci.yml", "codeql.yml", "dependency-review.yml", "scorecard.yml"):
        assert wanted in names
    assert any("secret" in n for n in names)
    assert (GITHUB / "dependabot.yml").is_file()


@pytest.mark.parametrize("path", YAML_FILES, ids=lambda p: p.name)
def test_every_uses_is_sha_pinned_or_marked(path: Path) -> None:
    bad = [
        u
        for u in _uses_lines(path)
        if not u.startswith("./") and not PINNED.match(u) and not TODO.search(u)
    ]
    assert bad == [], f"{path.name}: unpinned actions {bad}"


@pytest.mark.parametrize("path", YAML_FILES, ids=lambda p: p.name)
def test_no_pull_request_target(path: Path) -> None:
    doc = _load(path)
    triggers = _triggers(doc)
    names = [triggers] if isinstance(triggers, str) else list(triggers or [])
    assert "pull_request_target" not in names
    code = [line.split("#", 1)[0] for line in path.read_text(encoding="utf-8").splitlines()]
    assert not any(TRIGGER.search(line) for line in code), path.name


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.name)
def test_permissions_on_workflow_and_every_job(path: Path) -> None:
    doc = _load(path)
    assert "permissions" in doc, f"{path.name}: no top-level permissions"
    top = doc["permissions"]
    # The workflow default grants reads only; jobs widen it one scope at a time.
    assert top == "read-all" or (isinstance(top, dict) and set(top.values()) <= {"read", "none"}), (
        f"{path.name}: top-level permissions {top}"
    )
    for name, job in doc["jobs"].items():
        assert "permissions" in job, f"{path.name}: job {name} has no permissions"
        assert job["permissions"] != "write-all"


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.name)
def test_checkout_never_persists_credentials(path: Path) -> None:
    doc = _load(path)
    for name, job in doc["jobs"].items():
        for step in job.get("steps", []):
            if str(step.get("uses", "")).startswith("actions/checkout@"):
                with_ = step.get("with") or {}
                assert with_.get("persist-credentials") is False, f"{path.name}:{name}"


def test_ci_keeps_the_three_os_three_python_matrix() -> None:
    doc = _load(GITHUB / "workflows" / "ci.yml")
    matrices = [job["strategy"]["matrix"] for job in doc["jobs"].values() if "strategy" in job]
    assert any(
        set(m.get("os", [])) == {"ubuntu-latest", "windows-latest", "macos-latest"}
        and set(m.get("python", [])) == {"3.11", "3.12", "3.13"}
        for m in matrices
    )


def test_dependabot_covers_uv_and_actions() -> None:
    doc = _load(GITHUB / "dependabot.yml")
    ecosystems = {u["package-ecosystem"] for u in doc["updates"]}
    assert {"uv", "github-actions"} <= ecosystems


def test_pinned_pattern_rejects_tags_and_short_shas() -> None:
    assert PINNED.match("actions/checkout@" + "a" * 40 + " # v7.0.1")
    assert not PINNED.match("actions/checkout@v4")
    assert not PINNED.match("actions/checkout@abc1234 # v4")
    assert not PINNED.match("actions/checkout@" + "a" * 40)

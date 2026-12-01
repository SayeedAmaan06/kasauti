"""ci.yml runs actionlint from a checksum-verified, pinned release binary."""

from __future__ import annotations

from typing import Any

import pytest
from action_helpers import SELFTEST, WORKFLOWS, load, steps_of

CI = WORKFLOWS / "ci.yml"
DIGEST = "8aca8db96f1b94770f1b0d72b6dddcb1ebb8123cb3712530b08cc387b349a3d8"


@pytest.fixture(scope="module")
def ci() -> dict[str, Any]:
    return load(CI)


def test_actionlint_job_is_read_only(ci: dict[str, Any]) -> None:
    job = ci["jobs"]["actionlint"]
    assert job["permissions"] == {"contents": "read"}
    assert job["runs-on"] == "ubuntu-latest"


def test_actionlint_binary_is_pinned_and_verified(ci: dict[str, Any]) -> None:
    job = ci["jobs"]["actionlint"]
    script = "\n".join(s.get("run", "") for s in job["steps"])
    env = {k: v for s in job["steps"] for k, v in (s.get("env") or {}).items()}
    assert env["ACTIONLINT_VERSION"] == "1.7.12"
    assert env["ACTIONLINT_SHA256"] == DIGEST
    assert "sha256sum --check --strict" in script
    check = script.index("sha256sum --check --strict")
    assert check < script.index("tar ")
    assert script.index("tar ") < script.index('"$RUNNER_TEMP/actionlint"')


def test_actionlint_covers_the_workflows_and_the_action(ci: dict[str, Any]) -> None:
    job = ci["jobs"]["actionlint"]
    script = "\n".join(s.get("run", "") for s in job["steps"])
    assert ".github/workflows/" in script
    # actionlint reads a local action's action.yml where a workflow uses it: selftest does.
    assert any(step.get("uses") == "./" for _, step in steps_of(load(SELFTEST)))

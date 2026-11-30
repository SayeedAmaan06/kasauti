"""The release: tag equals version, bill of materials, provenance, trusted publishing."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest
from action_helpers import RELEASE, ROOT, load, needs_bash, run_script, step_by_id, triggers


@pytest.fixture(scope="module")
def release() -> dict[str, Any]:
    return load(RELEASE)


def _steps(job: dict[str, Any], prefix: str) -> list[dict[str, Any]]:
    return [s for s in job["steps"] if str(s.get("uses", "")).startswith(prefix)]


def test_runs_on_version_tags_only(release: dict[str, Any]) -> None:
    on = triggers(release)
    assert list(on) == ["push"]
    assert on["push"] == {"tags": ["v*"]}


def test_top_level_permissions_read_only(release: dict[str, Any]) -> None:
    assert release["permissions"] == {"contents": "read"}


def test_only_the_publish_job_gets_oidc_and_attestations(release: dict[str, Any]) -> None:
    publish = release["jobs"]["publish"]
    assert publish["permissions"] == {
        "contents": "read",
        "id-token": "write",
        "attestations": "write",
    }
    for name, job in release["jobs"].items():
        if name != "publish":
            assert job["permissions"] == {"contents": "read"}, name


def test_publish_uses_the_pypi_environment(release: dict[str, Any]) -> None:
    env = release["jobs"]["publish"]["environment"]
    assert env["name"] == "pypi"
    assert env["url"] == "https://pypi.org/p/kasauti"
    assert release["jobs"]["publish"]["needs"] == "build"


def test_trusted_publishing_has_no_token(release: dict[str, Any]) -> None:
    (step,) = _steps(release["jobs"]["publish"], "pypa/gh-action-pypi-publish@")
    with_ = step.get("with") or {}
    assert "password" not in with_
    assert "user" not in with_
    assert "secrets." not in RELEASE.read_text(encoding="utf-8")


def test_provenance_is_attested_for_the_dist(release: dict[str, Any]) -> None:
    (step,) = _steps(release["jobs"]["publish"], "actions/attest-build-provenance@")
    assert step["with"]["subject-path"] == "dist/*"


def test_build_job_makes_a_bill_of_materials(release: dict[str, Any]) -> None:
    (step,) = _steps(release["jobs"]["build"], "anchore/sbom-action@")
    assert step["with"]["format"] in {"cyclonedx-json", "spdx-json"}
    assert step["with"]["upload-release-assets"] is False


def test_build_job_refuses_a_tag_off_main(release: dict[str, Any]) -> None:
    build = release["jobs"]["build"]
    checkout = _steps(build, "actions/checkout@")[0]
    assert checkout["with"]["fetch-depth"] == 0
    wanted = 'git merge-base --is-ancestor "$GITHUB_SHA" origin/main'
    assert any(wanted in s.get("run", "") for s in build["steps"])


def test_build_job_runs_uv_build_after_the_version_check(release: dict[str, Any]) -> None:
    runs = [s.get("id") or s.get("run", "") for s in release["jobs"]["build"]["steps"]]
    assert "version" in runs
    build = next(i for i, r in enumerate(runs) if "uv build" in str(r))
    assert runs.index("version") < build


# --- the version check, run for real ----------------------------------------------------


def _version_env(tag: str) -> dict[str, str]:
    return {"GITHUB_REF_NAME": tag, "KASAUTI_PYTHON": sys.executable}


def _project(tmp_path: Path, init_version: str, toml_version: str) -> Path:
    (tmp_path / "src" / "kasauti").mkdir(parents=True)
    (tmp_path / "src" / "kasauti" / "__init__.py").write_text(
        f'"""x"""\n\n__version__ = "{init_version}"\n', encoding="utf-8"
    )
    (tmp_path / "pyproject.toml").write_text(
        f'[project]\nname = "kasauti"\nversion = "{toml_version}"\n', encoding="utf-8"
    )
    return tmp_path


@needs_bash
def test_version_check_passes_on_the_real_repo(release: dict[str, Any]) -> None:
    script = step_by_id(release, "version")["run"]
    from kasauti import __version__

    done = run_script(script, cwd=ROOT, env=_version_env(f"v{__version__}"))
    assert done.returncode == 0, done.stdout + done.stderr


@needs_bash
@pytest.mark.parametrize(
    ("tag", "init", "toml"),
    [("v0.2.0", "0.1.0", "0.1.0"), ("v0.1.0", "0.1.1", "0.1.0"), ("v0.1.0", "0.1.0", "0.1.1")],
)
def test_version_check_fails_on_mismatch(
    release: dict[str, Any], tmp_path: Path, tag: str, init: str, toml: str
) -> None:
    project = _project(tmp_path / "p", init, toml)
    script = step_by_id(release, "version")["run"]
    done = run_script(script, cwd=project, env=_version_env(tag))
    assert done.returncode != 0
    assert "::error" in done.stdout

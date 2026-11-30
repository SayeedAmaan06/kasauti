"""The release: tag equals version, bill of materials, provenance, trusted publishing."""

from __future__ import annotations

import hashlib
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


def test_each_job_gets_only_what_it_needs(release: dict[str, Any]) -> None:
    jobs = release["jobs"]
    assert set(jobs) == {"build", "publish", "github-release"}
    # The build job runs the build backend and a third-party SBOM tool: no OIDC, no writes.
    assert jobs["build"]["permissions"] == {"contents": "read", "actions": "read"}
    assert jobs["publish"]["permissions"] == {
        "contents": "read",
        "id-token": "write",
        "attestations": "write",
    }
    assert jobs["github-release"]["permissions"] == {"contents": "write"}


def test_every_job_runs_only_in_the_kasauti_repository(release: dict[str, Any]) -> None:
    for name, job in release["jobs"].items():
        assert job["if"] == "github.repository == 'SayeedAmaan06/kasauti'", name


def test_build_requires_a_green_ci_run_on_the_tagged_commit(release: dict[str, Any]) -> None:
    build = release["jobs"]["build"]
    ids = [s.get("id") or s.get("run", "") for s in build["steps"]]
    check = step_by_id(release, "ci-passed")
    assert check["env"]["GH_TOKEN"] == "${{ github.token }}"
    assert "actions/workflows/ci.yml/runs" in check["run"]
    assert 'head_sha="$GITHUB_SHA"' in check["run"]
    built = next(i for i, s in enumerate(build["steps"]) if "uv build" in s.get("run", ""))
    assert ids.index("ci-passed") < built


def _fake_gh(tmp_path: Path, answer: str, code: int = 0) -> Path:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "gh-argv.txt"
    fake = bin_dir / "gh"
    fake.write_text(
        f'#!/usr/bin/env bash\nprintf "%s\\n" "$@" > "{log.as_posix()}"\n'
        f'printf "%s\\n" "{answer}"\nexit {code}\n',
        encoding="utf-8",
        newline="\n",
    )
    fake.chmod(0o755)
    return bin_dir


@needs_bash
@pytest.mark.parametrize(
    ("answer", "code", "ok"),
    [("1", 0, True), ("3", 0, True), ("0", 0, False), ("", 0, False), ("1", 1, False)],
)
def test_ci_passed_check_decides(
    release: dict[str, Any], tmp_path: Path, answer: str, code: int, ok: bool
) -> None:
    bin_dir = _fake_gh(tmp_path, answer, code)
    env = {"GITHUB_SHA": "a" * 40, "GITHUB_REPOSITORY": "o/r", "GH_TOKEN": "t"}
    script = step_by_id(release, "ci-passed")["run"]
    done = run_script(script, cwd=tmp_path, env=env, extra_path=bin_dir)
    assert (done.returncode == 0) is ok, done.stdout + done.stderr
    argv = (tmp_path / "gh-argv.txt").read_text(encoding="utf-8").splitlines()
    assert "head_sha=" + "a" * 40 in argv
    assert "status=success" in argv


def test_build_uses_the_hashed_build_backend(release: dict[str, Any]) -> None:
    build = next(s for s in release["jobs"]["build"]["steps"] if "uv build" in s.get("run", ""))
    assert "--require-hashes -r requirements/build.txt" in build["run"]
    assert "--no-build-isolation" in build["run"]


def test_build_job_hands_a_digest_manifest_to_later_jobs(release: dict[str, Any]) -> None:
    build = release["jobs"]["build"]
    assert build["outputs"]["dist-digests"] == "${{ steps.build.outputs.dist-digests }}"
    assert build["outputs"]["sbom-digests"] == "${{ steps.digests.outputs.sbom-digests }}"
    # dist/ is hashed in the step that built it, before the third-party SBOM step runs,
    # and checked again after it.
    ids = [s.get("id") or s.get("uses", "") for s in build["steps"]]
    sbom = next(i for i, n in enumerate(ids) if n.startswith("anchore/sbom-action@"))
    assert ids.index("build") < sbom < ids.index("digests")
    assert "sha256sum dist/*" in step_by_id(release, "build")["run"]
    digests = step_by_id(release, "digests")
    assert digests["env"]["KASAUTI_DIST_DIGESTS"] == "${{ steps.build.outputs.dist-digests }}"
    assert "sha256sum --check --strict" in digests["run"]
    assert "sha256sum dist-sbom/*" in digests["run"]
    for name in ("publish", "github-release"):
        job = release["jobs"][name]
        verify = step_by_id({"jobs": {name: job}}, "verify")
        assert verify["env"]["KASAUTI_DIGESTS"] == "${{ needs.build.outputs.dist-digests }}"
        assert verify["env"]["KASAUTI_SBOM_DIGESTS"] == "${{ needs.build.outputs.sbom-digests }}"
        assert "sha256sum --check --strict" in verify["run"]
        ids = [s.get("id") or s.get("uses", "") for s in job["steps"]]
        later = [i for i, n in enumerate(ids) if n != "verify" and not n.startswith("actions/d")]
        assert all(ids.index("verify") < i for i in later), name


@needs_bash
@pytest.mark.parametrize("tamper", ["none", "change", "extra", "missing", "hidden", "nested"])
def test_verify_step_refuses_files_the_build_job_did_not_make(
    release: dict[str, Any], tmp_path: Path, tamper: str
) -> None:
    (tmp_path / "dist").mkdir()
    (tmp_path / "dist-sbom").mkdir()
    files = {"dist/k.whl": b"wheel", "dist/k.tar.gz": b"sdist", "dist-sbom/k.cdx.json": b"{}"}
    for rel, data in files.items():
        (tmp_path / rel).write_bytes(data)
    sums = {r: f"{hashlib.sha256(d).hexdigest()}  {r}\n" for r, d in files.items()}
    manifest = "".join(v for r, v in sums.items() if r.startswith("dist/"))
    sbom_manifest = "".join(v for r, v in sums.items() if r.startswith("dist-sbom/"))
    if tamper == "hidden":
        (tmp_path / "dist/.evil.whl").write_bytes(b"evil")
    elif tamper == "nested":
        (tmp_path / "dist/sub").mkdir()
        (tmp_path / "dist/sub/evil.whl").write_bytes(b"evil")
    elif tamper == "change":
        (tmp_path / "dist/k.whl").write_bytes(b"evil")
    elif tamper == "extra":
        (tmp_path / "dist/evil.whl").write_bytes(b"evil")
    elif tamper == "missing":
        (tmp_path / "dist/k.whl").unlink()
    verify = step_by_id({"jobs": {"p": release["jobs"]["publish"]}}, "verify")["run"]
    done = run_script(
        verify,
        cwd=tmp_path,
        env={
            "KASAUTI_DIGESTS": manifest,
            "KASAUTI_SBOM_DIGESTS": sbom_manifest,
            "RUNNER_TEMP": str(tmp_path),
        },
    )
    assert (done.returncode == 0) is (tamper == "none"), done.stdout + done.stderr


def test_publish_attests_provenance_and_the_bill_of_materials(release: dict[str, Any]) -> None:
    publish = release["jobs"]["publish"]
    (sbom,) = _steps(publish, "actions/attest-sbom@")
    assert sbom["with"]["subject-path"] == "dist/*"
    assert sbom["with"]["sbom-path"] == "dist-sbom/kasauti.cdx.json"
    ids = [s.get("uses", "") for s in publish["steps"]]
    pypi = next(i for i, u in enumerate(ids) if u.startswith("pypa/gh-action-pypi-publish@"))
    assert next(i for i, u in enumerate(ids) if u.startswith("actions/attest-sbom@")) < pypi


def test_github_release_carries_the_bill_of_materials(release: dict[str, Any]) -> None:
    job = release["jobs"]["github-release"]
    assert job["needs"] == ["build", "publish"]
    step = step_by_id({"jobs": {"r": job}}, "github-release")
    assert step["env"]["GH_TOKEN"] == "${{ github.token }}"
    assert "dist-sbom/kasauti.cdx.json" in step["run"]
    assert "--verify-tag" in step["run"]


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
    assert "PYPI_API_TOKEN" not in RELEASE.read_text(encoding="utf-8")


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
    steps = release["jobs"]["build"]["steps"]
    build = next(i for i, s in enumerate(steps) if "uv build" in s.get("run", ""))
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

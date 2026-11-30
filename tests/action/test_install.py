"""Installing Kasauti next to secrets: every download pinned by hash."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path
from typing import Any

import pytest
from action_helpers import ACTION, ROOT, load, needs_bash, run_script, step_by_id

BUILD_REQS = ROOT / "requirements" / "build.txt"
REQUIREMENT = re.compile(r"^([A-Za-z0-9._-]+)==(\S+) \\$")


def _requirements() -> dict[str, str]:
    lines = BUILD_REQS.read_text(encoding="utf-8").splitlines()
    return {m.group(1).lower(): m.group(2) for ln in lines if (m := REQUIREMENT.match(ln))}


def test_build_requirements_pin_the_backend_pyproject_names() -> None:
    with (ROOT / "pyproject.toml").open("rb") as fh:
        requires = tomllib.load(fh)["build-system"]["requires"]
    assert requires == ["hatchling==1.33.0"], "update requirements/build.txt with pyproject"
    name, version = requires[0].split("==")
    assert _requirements()[name] == version


def test_every_build_requirement_is_exact_and_hashed() -> None:
    text = BUILD_REQS.read_text(encoding="utf-8")
    blocks = [b for b in re.split(r"\n(?=[A-Za-z])", text) if b and not b.startswith("#")]
    assert len(blocks) == len(_requirements()) >= 1
    for block in blocks:
        assert "==" in block.splitlines()[0], block
        assert re.search(r"--hash=sha256:[0-9a-f]{64}", block), block


# --- the install script, run for real against a fake uv ----------------------------------

FAKE_UV = r"""#!/usr/bin/env bash
printf '%s\n' "$*" >> "$UV_LOG"
[ "$1" = "${UV_FAIL:-}" ] && exit 3
cmd="$1"
for a in "$@"; do last="$a"; done
while [ $# -gt 1 ]; do
  case "$cmd $1" in
    "export -o") printf 'x==1 \\\n    --hash=sha256:00\n' > "$2" ;;
    "build --out-dir") mkdir -p "$2"; : > "$2/kasauti-0.1.0-py3-none-any.whl" ;;
  esac
  shift
done
if [ "$cmd" = venv ]; then
  mkdir -p "$last/bin"; : > "$last/bin/kasauti"; chmod +x "$last/bin/kasauti"
fi
exit 0
"""


def _run_install(tmp_path: Path, **env: str) -> tuple[Any, list[str]]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake = bin_dir / "uv"
    fake.write_text(FAKE_UV, encoding="utf-8", newline="\n")
    fake.chmod(0o755)
    log = tmp_path / "uv.log"
    temp = tmp_path / "runner-temp"
    temp.mkdir()
    full = {
        "UV_LOG": str(log),
        "RUNNER_TEMP": temp.as_posix(),
        "GITHUB_PATH": str(tmp_path / "github_path"),
        "KASAUTI_ACTION_PATH": "/action",
        # `uv run pytest` exports its own VIRTUAL_ENV: blank unless a test sets one.
        "VIRTUAL_ENV": "",
        **env,
    }
    script = step_by_id(load(ACTION), "install")["run"]
    done = run_script(script, cwd=tmp_path, env=full, extra_path=bin_dir)
    calls = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
    return done, calls


def _check_calls(calls: list[str], target: str) -> None:
    export = next(c for c in calls if c.startswith("export "))
    assert "--locked --no-emit-project --no-dev --format requirements-txt" in export
    assert "--project /action" in export
    pip = [c for c in calls if c.startswith("pip install")]
    assert any("--require-hashes -r /action/requirements/build.txt" in c for c in pip)
    runtime = [c for c in pip if c.startswith(f"pip install --python {target} ")]
    assert len(runtime) == 2
    assert "--reinstall --require-hashes -r" in runtime[0]
    assert "--no-deps" in runtime[1]
    assert runtime[1].endswith(".whl")
    build = next(c for c in calls if c.startswith("build "))
    assert "--no-build-isolation" in build
    assert build.endswith("/action")


@needs_bash
def test_install_into_an_active_venv(tmp_path: Path) -> None:
    venv = (tmp_path / "target-venv").as_posix()
    done, calls = _run_install(tmp_path, VIRTUAL_ENV=venv)
    assert done.returncode == 0, done.stdout + done.stderr
    _check_calls(calls, venv)
    assert not (tmp_path / "github_path").exists(), "the venv is already on PATH"


@needs_bash
def test_install_into_its_own_venv_puts_only_kasauti_on_path(tmp_path: Path) -> None:
    done, calls = _run_install(tmp_path)
    assert done.returncode == 0, done.stdout + done.stderr
    temp = (tmp_path / "runner-temp").as_posix()
    _check_calls(calls, f"{temp}/kasauti-venv")
    (bin_dir,) = (tmp_path / "github_path").read_text(encoding="utf-8").splitlines()
    assert sorted(p.name for p in Path(bin_dir).iterdir()) == ["kasauti"]
    wrapper = (Path(bin_dir) / "kasauti").read_text(encoding="utf-8")
    assert f'exec "{temp}/kasauti-venv/bin/kasauti" "$@"' in wrapper


@needs_bash
@pytest.mark.parametrize("failing", ["export", "build", "pip"])
def test_install_stops_on_the_first_failure(tmp_path: Path, failing: str) -> None:
    done, calls = _run_install(tmp_path, UV_FAIL=failing)
    assert done.returncode != 0
    assert calls[-1].startswith(failing)
    assert not (tmp_path / "github_path").exists()

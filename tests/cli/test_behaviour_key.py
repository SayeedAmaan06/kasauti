"""The shortcut's behaviour key covers what fingerprint globs cannot."""

from __future__ import annotations

from pathlib import Path

import pytest

from kasauti.manifest import behaviour_key
from kasauti.models import Case, SuiteConfig

CASES = [Case(id="c1", input={"a": 1})]


def _suite(**changes: object) -> SuiteConfig:
    data: dict[str, object] = {
        "name": "s",
        "target": {"type": "command", "run": "{python} t.py"},
        "cases": "cases.jsonl",
        "fingerprint": ["t.py"],
        **changes,
    }
    return SuiteConfig.model_validate(data)


@pytest.fixture
def root(tmp_path: Path) -> Path:
    (tmp_path / "t.py").write_text("print(1)\n", encoding="utf-8")
    return tmp_path


def _changes_key(root: Path, suite: SuiteConfig, path: Path, text: str) -> bool:
    before = behaviour_key(suite, root, CASES)
    path.write_text(text, encoding="utf-8")
    after = behaviour_key(suite, root, CASES)
    assert before is not None
    return before != after


def test_a_custom_check_module_outside_the_globs_changes_the_key(root: Path) -> None:
    (root / "mycheck.py").write_text("def ok(case, out):\n    return True\n", encoding="utf-8")
    suite = _suite(checks=[{"check": "custom", "function": "mycheck:ok"}])
    edit = "def ok(case, out):\n    return False\n"
    assert _changes_key(root, suite, root / "mycheck.py", edit)


def test_a_custom_check_in_a_package_changes_the_key(root: Path) -> None:
    (root / "pkg").mkdir()
    (root / "pkg" / "__init__.py").write_text("X = 1\n", encoding="utf-8")
    suite = _suite(checks=[{"check": "custom", "function": "pkg:ok"}])
    assert _changes_key(root, suite, root / "pkg" / "__init__.py", "X = 2\n")


def test_a_python_target_module_outside_the_globs_changes_the_key(root: Path) -> None:
    (root / "app").mkdir()
    (root / "app" / "bot.py").write_text("def reply(x):\n    return x\n", encoding="utf-8")
    suite = _suite(target={"type": "python", "function": "app.bot:reply"})
    assert _changes_key(root, suite, root / "app" / "bot.py", "def reply(x):\n    return 0\n")


def test_rubric_file_contents_change_the_key_even_when_the_rubric_parses_alike(
    root: Path,
) -> None:
    rubric = "name: r\nversion: 1\ncriteria:\n  - id: polite\n    question: Is the reply polite?\n"
    (root / "rubric.yaml").write_text(rubric, encoding="utf-8")
    judge = {"check": "judge", "rubric": "rubric.yaml", "model": "m"}
    suite = _suite(checks=[judge])
    assert _changes_key(root, suite, root / "rubric.yaml", "# edited\n" + rubric)


def test_calibration_file_contents_change_the_key(root: Path) -> None:
    (root / "cal.json").write_text("{}", encoding="utf-8")
    judge = {"check": "judge", "rubric": "r.yaml", "model": "m", "calibration": "cal.json"}
    assert _changes_key(root, _suite(checks=[judge]), root / "cal.json", '{"q0": 1}')


def test_an_untouched_tree_keeps_the_key(root: Path) -> None:
    (root / "mycheck.py").write_text("def ok(case, out):\n    return True\n", encoding="utf-8")
    suite = _suite(checks=[{"check": "custom", "function": "mycheck:ok"}])
    assert behaviour_key(suite, root, CASES) == behaviour_key(suite, root, CASES)


def test_a_python_target_module_not_under_the_root_disables_the_shortcut(root: Path) -> None:
    suite = _suite(target={"type": "python", "function": "installed_pkg.bot:reply"})
    assert behaviour_key(suite, root, CASES) is None

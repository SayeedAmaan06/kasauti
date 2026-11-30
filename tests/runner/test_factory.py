"""make_target dispatches on the spec type and returns a Target."""

from __future__ import annotations

from pathlib import Path

import pytest

from kasauti.models import TargetSpec
from kasauti.protocols import Target
from kasauti.targets.command import CommandTarget
from kasauti.targets.factory import make_target
from kasauti.targets.http import HttpTarget
from kasauti.targets.openai import OpenAITarget
from kasauti.targets.python import PythonTarget


@pytest.mark.parametrize(
    ("spec", "kind"),
    [
        (TargetSpec(type="command", run="x"), CommandTarget),
        (TargetSpec(type="http", url="https://h.invalid"), HttpTarget),
        (TargetSpec(type="python", function="m:f"), PythonTarget),
        (TargetSpec(type="openai", model="m"), OpenAITarget),
    ],
)
async def test_make_target(spec: TargetSpec, kind: type, tmp_path: Path) -> None:
    target = make_target(spec, tmp_path)
    assert isinstance(target, kind)
    assert isinstance(target, Target)
    await target.aclose()

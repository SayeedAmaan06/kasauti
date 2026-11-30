"""Build a ``Target`` from its spec."""

from __future__ import annotations

from pathlib import Path

from kasauti.models import TargetSpec
from kasauti.protocols import Target
from kasauti.targets.command import CommandTarget
from kasauti.targets.http import HttpTarget
from kasauti.targets.openai import OpenAITarget
from kasauti.targets.python import PythonTarget


def make_target(spec: TargetSpec, cwd: Path) -> Target:
    """``cwd`` is the directory holding ``kasauti.yaml``: the command's working
    directory and the import root of a ``python`` target."""
    if spec.type == "command":
        return CommandTarget(spec, cwd)
    if spec.type == "http":
        return HttpTarget(spec)
    if spec.type == "python":
        return PythonTarget(spec, cwd)
    return OpenAITarget(spec)

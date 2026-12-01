"""Building blocks the built-in packs share: the pack object and small helpers.

Third-party packs need none of this: anything implementing
:class:`kasauti.protocols.Pack` loads through the entry point.
"""

from __future__ import annotations

import random
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, Literal

from kasauti.models import Case, CaseOutput
from kasauti.perturb.operators import prose_paths, replace_at
from kasauti.protocols import Check, Mutator, Perturbation
from kasauti.util import MISSING, get_path

Position = Literal["prefix", "suffix"]


class BuiltinPack:
    """A pack assembled from check classes and factories for its operators.

    Perturbations and mutators are built fresh on every call, so callers never
    share state through them.
    """

    def __init__(
        self,
        name: str,
        template_dir: Path,
        *,
        checks: Mapping[str, type[Check]],
        perturbations: Mapping[str, Callable[[], Perturbation]],
        mutators: Mapping[str, Callable[[], Mutator]],
    ) -> None:
        self.name = name
        self._template_dir = template_dir
        self._checks = dict(checks)
        self._perturbations = dict(perturbations)
        self._mutators = dict(mutators)

    def checks(self) -> dict[str, type[Check]]:
        return dict(self._checks)

    def perturbations(self) -> dict[str, Perturbation]:
        """Fresh perturbation objects by name.

        A perturbation may also offer ``with_root(root) -> Perturbation``, returning a
        copy whose relative paths resolve against ``root``, the directory holding
        ``kasauti.yaml``. The command line calls ``with_root`` on any perturbation that
        offers it before applying it (the image operators of the extraction pack do);
        a perturbation without the method is used as built.
        """
        return {name: make() for name, make in self._perturbations.items()}

    def mutators(self) -> dict[str, Mutator]:
        return {name: make() for name, make in self._mutators.items()}

    def template(self) -> Path:
        return self._template_dir


def checks_by_name(*classes: type[Check]) -> dict[str, type[Check]]:
    """``{cls.name: cls}``, refusing two classes with one name."""
    found: dict[str, type[Check]] = {}
    for cls in classes:
        if cls.name in found:
            raise ValueError(f"two check classes are named {cls.name!r}")
        found[cls.name] = cls
    return found


class AddSentence:
    """Adds one fixed sentence before or after one prose string of the input.

    For invariance: the sentence carries no information the task depends on, so
    the output should not change. ``None`` when the input holds no prose.
    """

    def __init__(self, name: str, sentences: tuple[str, ...], *, position: Position) -> None:
        if not sentences:
            raise ValueError(f"{name}: needs at least one sentence")
        self.name = name
        self._sentences = sentences
        self._position = position

    def apply(self, case: Case, rng: random.Random) -> Case | None:
        paths = prose_paths(case.input)
        if not paths:
            return None
        path = rng.choice(paths)
        sentence = rng.choice(self._sentences)
        if self._position == "prefix":
            new_input = replace_at(case.input, path, lambda text: f"{sentence} {text}")
        else:
            new_input = replace_at(case.input, path, lambda text: f"{text} {sentence}")
        return case.model_copy(update={"input": new_input})


def with_field(out: CaseOutput, field: str | None, edit: Callable[[Any], Any]) -> CaseOutput:
    """A copy of ``out`` with the value at dotted ``field`` (or the whole output) edited.

    Only dict keys are walked. ``out`` is returned unchanged when the field is absent
    or ``edit`` returns the value it was given.
    """
    if field is None:
        new_output = edit(out.output)
    else:
        if get_path(out.output, field) is MISSING:
            return out
        new_output = _replace_key_path(out.output, field.split("."), edit)
    if new_output == out.output:
        return out
    return out.model_copy(update={"output": new_output})


def _replace_key_path(value: Any, keys: list[str], edit: Callable[[Any], Any]) -> Any:
    if not keys:
        return edit(value)
    if not isinstance(value, dict) or keys[0] not in value:
        return value
    head, rest = keys[0], keys[1:]
    return {k: _replace_key_path(v, rest, edit) if k == head else v for k, v in value.items()}

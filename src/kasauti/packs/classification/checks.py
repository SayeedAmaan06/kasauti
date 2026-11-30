"""Classification checks: the label is one of the allowed set; accuracy per class."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass

from kasauti.checks.base import BaseCheck
from kasauti.checks.text import normalize_text, values_equal
from kasauti.models import Case, CaseOutput, CheckResult, CheckSpec
from kasauti.util import MISSING, get_path


class LabelInSet(BaseCheck):
    """The field is a string from ``labels``. ``ignore_case: true`` compares normalised text."""

    name = "label_in_set"
    required_params = frozenset({"labels"})
    optional_params = frozenset({"ignore_case"})

    def __init__(self, spec: CheckSpec) -> None:
        super().__init__(spec)
        labels = self.params.get("labels")
        if (
            not isinstance(labels, list)
            or not labels
            or not all(isinstance(label, str) for label in labels)
        ):
            raise ValueError(f"{self.name}: needs a non-empty 'labels' list of strings")
        ignore_case = self.params.get("ignore_case", False)
        if not isinstance(ignore_case, bool):
            raise ValueError(f"{self.name}: 'ignore_case' must be true or false")
        self.ignore_case = ignore_case
        self.labels = frozenset(self._key(label) for label in labels)

    def _key(self, label: str) -> str:
        return normalize_text(label) if self.ignore_case else label

    async def _score(self, case: Case, out: CaseOutput) -> CheckResult:
        value = self.actual(out)
        if not isinstance(value, str):
            return self.result(0.0, "label is not a string")
        if self._key(value) in self.labels:
            return self.result(1.0)
        # Not the value itself: an unexpected label can be free text from the model.
        return self.result(0.0, f"label is not one of the {len(self.labels)} allowed labels")


@dataclass(frozen=True)
class ClassAccuracy:
    label: str
    correct: int
    total: int

    @property
    def accuracy(self) -> float:
        return self.correct / self.total if self.total else 0.0


def per_class_accuracy(
    cases: list[Case], outputs: list[CaseOutput], field: str = "label"
) -> dict[str, ClassAccuracy]:
    """Accuracy per expected label, over every scored trial.

    Cases with no expected ``field`` and errored outputs are skipped. An output
    missing the field counts as wrong. Labels compare as the ``equals`` check does.
    Raises ``ValueError`` when an output names a case not in ``cases``.
    """
    by_id = {case.id: case for case in cases}
    unknown = sorted({o.case_id for o in outputs if o.case_id not in by_id})
    if unknown:
        raise ValueError(f"outputs for unknown case id(s): {', '.join(unknown)}")
    totals: Counter[str] = Counter()
    correct: Counter[str] = Counter()
    for out in outputs:
        expected = get_path(by_id[out.case_id].expected, field)
        if expected is MISSING or out.error is not None:
            continue
        label = str(expected)
        actual = get_path(out.output, field)
        totals[label] += 1
        if actual is not MISSING and values_equal(actual, expected):
            correct[label] += 1
    return {
        label: ClassAccuracy(label=label, correct=correct[label], total=totals[label])
        for label in sorted(totals)
    }

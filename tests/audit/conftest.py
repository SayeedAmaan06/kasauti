"""Fixtures for the audit tests; makes ``audit_helpers`` importable under importlib mode."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from audit_helpers import make_check  # noqa: E402

from kasauti.models import Case, CaseOutput  # noqa: E402
from kasauti.protocols import Check  # noqa: E402


@pytest.fixture
def invoice_cases() -> list[Case]:
    return [
        Case(
            id=f"inv{i}",
            input={"text": f"invoice {i}"},
            expected={
                "total": 12_345 + i * 1_000,
                "date": f"2026-03-0{i + 1}",
                "vendor": f"Vendor {i}",
            },
        )
        for i in range(4)
    ]


@pytest.fixture
def invoice_outputs(invoice_cases: list[Case]) -> list[CaseOutput]:
    return [
        CaseOutput(
            case_id=c.id,
            trial=0,
            output={
                **c.expected,
                "items": [{"name": "rice", "qty": 2}, {"name": "dal", "qty": 1}],
                "notes": "paid in cash",
            },
        )
        for c in invoice_cases
    ]


@pytest.fixture
def invoice_checks() -> list[Check]:
    return [
        make_check(check="number_within", field="total", metric="total"),
        make_check(check="date_equals", field="date", metric="date"),
        make_check(check="equals", field="vendor", metric="vendor"),
    ]

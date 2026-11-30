"""Structural checks: json_schema."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError, ValidationError

from kasauti.checks.base import BaseCheck
from kasauti.models import Case, CaseOutput, CheckResult, CheckSpec

MAX_REPORTED_ERRORS = 3


def _schema_location(error: ValidationError) -> str:
    """The failing rule as a path into the schema, e.g. ``#/properties/total/type``."""
    return "#/" + "/".join(str(part) for part in error.schema_path)


class JsonSchema(BaseCheck):
    """Output (or ``field``) validates against the JSON Schema in ``schema``."""

    name = "json_schema"
    required_params = frozenset({"schema"})

    def __init__(self, spec: CheckSpec, *, root: Path | None = None) -> None:
        super().__init__(spec, root=root)
        schema: Any = self.params.get("schema")
        if not isinstance(schema, dict):
            raise ValueError(f"{self.name}: needs a 'schema' object")
        try:
            Draft202012Validator.check_schema(schema)
        except SchemaError as exc:
            raise ValueError(f"{self.name}: invalid 'schema': {exc.message}") from exc
        self.validator = Draft202012Validator(schema)

    async def _score(self, case: Case, out: CaseOutput) -> CheckResult:
        errors = sorted(self.validator.iter_errors(self.actual(out)), key=_schema_location)
        if not errors:
            return self.result(1.0)
        # Name the schema rule only. The message and the instance path both carry
        # output data (values, and keys under additionalProperties).
        where = [_schema_location(e) for e in errors[:MAX_REPORTED_ERRORS]]
        more = len(errors) - len(where)
        detail = "schema violations at " + ", ".join(where) + (f" and {more} more" if more else "")
        return self.result(0.0, detail)

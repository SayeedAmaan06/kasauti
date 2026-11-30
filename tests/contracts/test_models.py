"""Wave 0: the frozen contracts round-trip, and the recorded fixtures validate."""

from __future__ import annotations

import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from kasauti.models import (
    Calibration,
    Case,
    CaseOutput,
    CaseScore,
    CheckResult,
    CheckSpec,
    Comparison,
    GateSpec,
    KasautiConfig,
    MetricDelta,
    MetricGate,
    Model,
    RunManifest,
    RunResult,
    SuiteConfig,
    TargetSpec,
    TraceEvent,
    UnsupportedSchemaVersion,
    Verdict,
)
from kasauti.util import MISSING, canonical_json, get_path

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"

_MANIFEST = RunManifest(
    suite="s",
    split="dev",
    git_sha="abc",
    cases_hash="h",
    target_fingerprint="f",
    rubric_hashes={"tone": "r"},
    models={"judge": "m"},
    calibrations={"tone": Calibration(q0=0.8, q1=0.9, n0=30, n1=30, rubric_hash="r", model="m")},
    judge_metrics=["tone"],
    kasauti_version="0.1.0",
    seed=0,
    started_at=datetime(2026, 12, 1, tzinfo=UTC),
)
_TARGET = TargetSpec(type="command", run="python x.py", env=["KEY"])
_SUITE = SuiteConfig(
    name="s",
    target=_TARGET,
    cases="cases.jsonl",
    checks=[CheckSpec(check="equals", field="a", metric="m")],
    gate=GateSpec(metrics={"m": MetricGate(min=0.9, max_drop=0.02)}),
)
_OUTPUT = CaseOutput(
    case_id="c1",
    trial=0,
    output={"a": 1},
    trace=[TraceEvent(kind="tool_call", name="search", args={"q": "x"}, attrs={"k": 1})],
)
_SCORE = CaseScore(
    case_id="c1",
    trial=0,
    tier="quality",
    results=[CheckResult(check="equals", metric="m", score=1.0, passed=True)],
)
_DELTA = MetricDelta(
    metric="m",
    kind="binary",
    base=1.0,
    head=0.8,
    delta=-0.2,
    low=-0.3,
    high=-0.1,
    p_worse=0.99,
    n=40,
)

EXAMPLES: list[Model] = [
    Case(id="c1", input={"a": 1}, expected={"a": 1}, tags=["t"], cluster="k", derived_from="c0"),
    _OUTPUT,
    _SCORE,
    _MANIFEST,
    RunResult(manifest=_MANIFEST, outputs=[_OUTPUT], scores=[_SCORE]),
    _DELTA,
    Comparison(
        deltas=[_DELTA], added=["c9"], removed=["c8"], safety_failures=["s1"], error_rate=0.1
    ),
    Verdict(status="fail", reasons=["m fell"], exit_code=1),
    _TARGET,
    _SUITE,
    KasautiConfig(suites=[_SUITE]),
]


@pytest.mark.parametrize("example", EXAMPLES, ids=lambda m: type(m).__name__)
def test_model_round_trips_through_json(example: Model) -> None:
    restored = type(example).model_validate_json(example.model_dump_json())

    assert restored == example


@pytest.mark.parametrize("name", ["base", "head_regressed", "head_errors"])
def test_fixture_run_validates(name: str) -> None:
    run = RunResult.model_validate_json((FIXTURES / "runs" / f"{name}.json").read_text("utf-8"))

    assert run.manifest.suite == "toy"
    assert len(run.outputs) == len(run.scores) == 42


def test_fixture_runs_tell_the_three_stories() -> None:
    def load(name: str) -> RunResult:
        return RunResult.model_validate_json(
            (FIXTURES / "runs" / f"{name}.json").read_text("utf-8")
        )

    def failed(run: RunResult) -> int:
        return sum(1 for s in run.scores for r in s.results if not r.passed)

    def errored(run: RunResult) -> int:
        return sum(1 for o in run.outputs if o.error is not None)

    assert (failed(load("base")), errored(load("base"))) == (0, 0)
    assert (failed(load("head_regressed")), errored(load("head_regressed"))) == (8, 0)
    assert (failed(load("head_errors")), errored(load("head_errors"))) == (3, 5)


def test_committed_fixtures_match_the_generator() -> None:
    sys.path.insert(0, str(FIXTURES))
    try:
        import make_runs
    finally:
        sys.path.remove(str(FIXTURES))

    for relative, text in make_runs.build().items():
        assert (FIXTURES / relative).read_text("utf-8") == text, f"{relative} drifted"


def test_toy_config_validates() -> None:
    config = KasautiConfig.model_validate(
        yaml.safe_load((FIXTURES / "kasauti.yaml").read_text("utf-8"))
    )

    suite = config.suite("toy")
    assert suite.checks[1].params == {"patterns": ["ABCDE1234F"]}
    assert suite.checks[1].tags == ["safety"]
    assert suite.checks[0].metric_name == "answer"


def test_check_spec_collects_unknown_keys_into_params() -> None:
    spec = CheckSpec.model_validate({"check": "number_within", "field": "total", "tolerance": 1})

    assert spec.params == {"tolerance": 1}
    assert spec.metric_name == "number_within"


def test_unknown_schema_version_is_refused_with_a_clear_message() -> None:
    with pytest.raises(ValidationError, match="schema_version 2; this kasauti reads version 1"):
        KasautiConfig.model_validate({"schema_version": 2, "suites": []})
    with pytest.raises(ValidationError, match="run file has schema_version 9"):
        RunManifest.model_validate({**_MANIFEST.model_dump(), "schema_version": 9})
    assert issubclass(UnsupportedSchemaVersion, ValueError)


def test_models_are_immutable_and_reject_unknown_keys() -> None:
    with pytest.raises(ValidationError):
        Case.model_validate({"id": "c", "input": {}, "tire": "safety"})
    with pytest.raises(ValidationError):
        _DELTA.metric = "other"  # type: ignore[misc]


def test_target_spec_needs_the_field_for_its_type() -> None:
    with pytest.raises(ValidationError, match="'command' target needs 'run'"):
        TargetSpec(type="command")


def test_duplicate_suite_names_are_rejected() -> None:
    with pytest.raises(ValidationError, match="duplicate suite name"):
        KasautiConfig(suites=[_SUITE, _SUITE])


def test_get_path_reads_dotted_paths() -> None:
    value = {"items": [{"name": "rice"}, {"name": "dal"}], "total": 0}

    assert get_path(value, "items.1.name") == "dal"
    assert get_path(value, "total") == 0
    assert get_path(value, "items.5.name") is MISSING
    assert get_path(value, "total.x") is MISSING


def test_canonical_json_ignores_key_order() -> None:
    assert canonical_json({"b": 1, "a": "क"}) == canonical_json({"a": "क", "b": 1})


@pytest.mark.parametrize(
    "url",
    [
        "http://example.com/v1",
        "ftp://example.com",
        "https://user:pw@example.com",
        "http://169.254.169.254/latest/meta-data",
        "https://169.254.169.254/",
        "https://metadata.google.internal/",
        "https://metadata.google.internal./",
        "http://example.com./x",
        "not a url",
    ],
)
def test_unsafe_target_urls_are_refused(url: str) -> None:
    with pytest.raises(ValidationError):
        TargetSpec(type="http", url=url)


@pytest.mark.parametrize(
    "url",
    [
        "https://api.example.com/v1",
        "http://localhost:3000/x",
        "http://127.0.0.1:8080",
        "http://[::1]:9",
    ],
)
def test_https_and_loopback_target_urls_are_accepted(url: str) -> None:
    assert TargetSpec(type="http", url=url).url == url


def test_api_key_env_must_be_on_the_env_allowlist() -> None:
    with pytest.raises(ValidationError, match="must also be listed under env"):
        TargetSpec(type="openai", model="m", api_key_env="OPENAI_API_KEY")
    spec = TargetSpec(
        type="openai", model="m", api_key_env="OPENAI_API_KEY", env=["OPENAI_API_KEY"]
    )
    assert spec.api_key_env == "OPENAI_API_KEY"


@pytest.mark.parametrize("name", ["GITHUB_TOKEN", "github_token", "ACTIONS_RUNTIME_TOKEN"])
def test_ci_platform_credentials_cannot_be_exposed_to_a_target(name: str) -> None:
    with pytest.raises(ValidationError, match="CI platform credential"):
        TargetSpec(type="command", run="x", env=[name])


@pytest.mark.parametrize("path", ["items.--1", "items.²", "items.1x", "items."])
def test_get_path_treats_a_malformed_index_as_missing(path: str) -> None:
    assert get_path({"items": ["a", "b", "c"]}, path) is MISSING


def test_metric_delta_with_an_unbounded_interval_round_trips() -> None:
    delta = _DELTA.model_copy(update={"low": None, "high": None, "consistency": 0.9})

    assert MetricDelta.model_validate_json(delta.model_dump_json()) == delta


def test_suite_config_accepts_an_invariance_block() -> None:
    suite = SuiteConfig.model_validate(
        {
            **_SUITE.model_dump(),
            "fingerprint_env": ["EXTRACTION_MODEL"],
            "invariance": {"cases": "cases.inv.jsonl", "fields": ["total"], "ops": ["typos"]},
        }
    )

    assert suite.invariance is not None
    assert suite.invariance.fields == ["total"]

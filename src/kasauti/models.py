"""Frozen data contracts for Kasauti.

Owned by the lead. Agents never edit this file: a needed change goes in the
pull request as a ``CONTRACT-REQUEST`` line. Every model is immutable; build a
changed copy with ``model_copy(update=...)``.
"""

from __future__ import annotations

import ipaddress
from datetime import datetime
from typing import Any, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, model_validator

SCHEMA_VERSION = 1

Tier = Literal["quality", "safety"]
Split = Literal["dev", "holdout"]
Status = Literal["pass", "warn", "fail", "error"]
MetricKind = Literal["binary", "graded"]
TargetType = Literal["command", "http", "python", "openai"]
TraceKind = Literal["llm_call", "tool_call", "approval", "write"]

# Metrics the runner derives from every output. Lower is better for both.
COST_METRIC = "cost_usd"
LATENCY_METRIC = "latency_ms"
LOWER_IS_BETTER: frozenset[str] = frozenset({COST_METRIC, LATENCY_METRIC})

# Exit codes of `kasauti gate` and `kasauti ci`.
EXIT_OK = 0
EXIT_FAIL = 1
EXIT_ERROR = 2


class UnsupportedSchemaVersion(ValueError):
    """A config or run file was written by a format this version cannot read."""


def check_schema_version(found: int, what: str) -> None:
    """Refuse a file whose ``schema_version`` this package does not read."""
    if found != SCHEMA_VERSION:
        raise UnsupportedSchemaVersion(
            f"{what} has schema_version {found}; this kasauti reads version "
            f"{SCHEMA_VERSION}. Upgrade kasauti or migrate the file."
        )


_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
_METADATA_HOSTS = frozenset({"metadata.google.internal", "metadata.azure.internal"})


def check_target_url(url: str) -> None:
    """Refuse a target URL that would send secrets in clear text or reach link-local hosts.

    ``https`` is required except for loopback hosts, where a product's own dev
    server runs. Cloud metadata endpoints and link-local addresses are refused.
    """
    parts = urlsplit(url)
    # A trailing dot names the same host; strip it so it cannot dodge the checks below.
    host = (parts.hostname or "").lower().rstrip(".")
    if parts.scheme not in {"http", "https"} or not host:
        raise ValueError("a target url must be an http(s) URL with a host")
    if parts.username or parts.password:
        raise ValueError("a target url may not carry credentials; use env and headers")
    if host in _METADATA_HOSTS:
        raise ValueError("a target url may not point at a cloud metadata endpoint")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        address = None
    if address is not None and address.is_link_local:
        raise ValueError("a target url may not point at a link-local address")
    loopback = host in _LOOPBACK_HOSTS or (address is not None and address.is_loopback)
    if parts.scheme == "http" and not loopback:
        raise ValueError("a target url must use https unless the host is loopback")


class Model(BaseModel):
    """Base for every contract: immutable, and unknown keys are an error."""

    model_config = ConfigDict(extra="forbid", frozen=True)


# --------------------------------------------------------------------------
# Cases, outputs and scores
# --------------------------------------------------------------------------


class Case(Model):
    id: str
    input: dict[str, Any]
    expected: dict[str, Any] = Field(default_factory=dict)
    tags: list[str] = Field(default_factory=list)
    tier: Tier = "quality"
    split: Split = "dev"
    cluster: str | None = None
    derived_from: str | None = None


class TraceEvent(Model):
    kind: TraceKind
    name: str
    args: dict[str, Any] = Field(default_factory=dict)
    text: str = ""
    attrs: dict[str, Any] = Field(default_factory=dict)


class CaseOutput(Model):
    case_id: str
    trial: int
    output: Any = None
    trace: list[TraceEvent] = Field(default_factory=list)
    error: str | None = None
    latency_ms: float = 0
    cost_usd: float = 0
    cached: bool = False


class CheckResult(Model):
    check: str
    metric: str
    score: float
    passed: bool
    detail: str = ""
    error: str | None = None


class CaseScore(Model):
    case_id: str
    trial: int
    tier: Tier
    results: list[CheckResult]


class Calibration(Model):
    """A judge measured against human labels.

    ``q1`` is sensitivity (judge says yes when the human says yes) on ``n1``
    positive labels; ``q0`` is specificity on ``n0`` negative labels.
    ``threshold`` is the share of criteria that had to pass for the judge to
    say yes while it was measured; a check run at another threshold makes a
    different decision, which this calibration does not cover.
    """

    q0: float
    q1: float
    n0: int
    n1: int
    rubric_hash: str
    model: str
    threshold: float = 1.0


class RunManifest(Model):
    suite: str
    split: Split
    git_sha: str
    cases_hash: str
    target_fingerprint: str
    rubric_hashes: dict[str, str] = Field(default_factory=dict)
    models: dict[str, str] = Field(default_factory=dict)
    # Keyed by metric name: the calibration of the judge that scores it.
    calibrations: dict[str, Calibration] = Field(default_factory=dict)
    # Metric names scored by a judge, calibrated or not.
    judge_metrics: list[str] = Field(default_factory=list)
    trials: int = 1
    schema_version: int = SCHEMA_VERSION
    kasauti_version: str
    seed: int
    started_at: datetime

    @model_validator(mode="after")
    def _known_version(self) -> RunManifest:
        check_schema_version(self.schema_version, "run file")
        return self


class RunResult(Model):
    manifest: RunManifest
    outputs: list[CaseOutput]
    scores: list[CaseScore]
    # Case id to cluster, for cases that declare one. Compare averages a cluster into one unit.
    clusters: dict[str, str] = Field(default_factory=dict)


class MetricDelta(Model):
    metric: str
    kind: MetricKind
    base: float
    head: float
    delta: float
    # None when the interval is unbounded (a single unit). Never infinity: JSON cannot carry it.
    low: float | None
    high: float | None
    p_worse: float
    n: int
    # None when no drop of any size would be caught, or the comparison was skipped.
    detectable_drop: float | None = None
    pass_k: float | None = None
    # Share of head cases whose trials all agree (all pass or all fail). None with one trial.
    consistency: float | None = None
    flipped_to_fail: list[str] = Field(default_factory=list)
    flipped_to_pass: list[str] = Field(default_factory=list)
    # True when base and head are judge scores corrected for measured judge error.
    corrected: bool = False
    # Why the comparison rule was skipped for this metric, when it was.
    skipped_reason: str | None = None


class Comparison(Model):
    deltas: list[MetricDelta]
    added: list[str] = Field(default_factory=list)
    removed: list[str] = Field(default_factory=list)
    safety_failures: list[str] = Field(default_factory=list)
    # Safety cases whose head output errored, so nothing could be checked. The gate
    # treats any entry as `error`: an unverified safety case never passes quietly.
    safety_unchecked: list[str] = Field(default_factory=list)
    error_rate: float = 0
    notes: list[str] = Field(default_factory=list)


class Verdict(Model):
    status: Status
    reasons: list[str]
    exit_code: int


# --------------------------------------------------------------------------
# Config: kasauti.yaml
# --------------------------------------------------------------------------


class TargetSpec(Model):
    """How to call the system under test.

    ``command``: ``run`` is a command line; the case input goes to stdin as
    JSON and stdout must be one JSON value. ``http``: POST the input as JSON to
    ``url``. ``python``: ``function`` is ``module:function``, sync or async,
    taking the input dict. ``openai``: a bare chat model at ``url`` (an
    OpenAI-compatible base URL), named by ``model``.
    """

    type: TargetType
    run: str | None = None
    url: str | None = None
    function: str | None = None
    model: str | None = None
    system: str | None = None
    api_key_env: str | None = None
    # Names of environment variables the target may see. Nothing else is passed.
    env: list[str] = Field(default_factory=list)
    # Header values may reference allowed variables as ${NAME}.
    headers: dict[str, str] = Field(default_factory=dict)
    timeout_s: float = 60
    # Two retries by default: one flaky model call must not turn a run into an error.
    retries: int = 2
    concurrency: int = 4

    @model_validator(mode="after")
    def _required_for_type(self) -> TargetSpec:
        needed = {"command": "run", "http": "url", "python": "function", "openai": "model"}[
            self.type
        ]
        if getattr(self, needed) is None:
            raise ValueError(f"a {self.type!r} target needs {needed!r}")
        if self.timeout_s <= 0 or self.retries < 0 or self.concurrency < 1:
            raise ValueError("timeout_s must be > 0, retries >= 0 and concurrency >= 1")
        return self

    @model_validator(mode="after")
    def _secrets_stay_on_the_allowlist(self) -> TargetSpec:
        if self.api_key_env is not None and self.api_key_env not in self.env:
            raise ValueError(f"api_key_env {self.api_key_env!r} must also be listed under env")
        for name in self.env:
            if name.upper() == "GITHUB_TOKEN" or name.upper().startswith("ACTIONS_"):
                raise ValueError(f"env may not expose the CI platform credential {name!r}")
        return self

    @model_validator(mode="after")
    def _url_is_safe_to_call(self) -> TargetSpec:
        if self.url is not None:
            check_target_url(self.url)
        return self


_CHECK_KEYS = frozenset({"check", "metric", "field", "tags", "params"})


class CheckSpec(Model):
    """One check in a suite. Keys other than the named ones become ``params``."""

    check: str
    metric: str | None = None
    field: str | None = None
    # Run only on cases carrying at least one of these tags. Empty means all cases.
    tags: list[str] = Field(default_factory=list)
    params: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def _collect_params(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        extra = {k: v for k, v in data.items() if k not in _CHECK_KEYS}
        if not extra:
            return data
        known = {k: v for k, v in data.items() if k in _CHECK_KEYS}
        return {**known, "params": {**dict(data.get("params") or {}), **extra}}

    @property
    def metric_name(self) -> str:
        return self.metric or self.check


class MetricGate(Model):
    """Gate rules for one metric.

    Higher-is-better metrics use ``min`` (floor on the head level) and
    ``max_drop`` (largest tolerated fall, head minus base). The lower-is-better
    metrics ``cost_usd`` and ``latency_ms`` use ``max`` and ``max_rise``.
    """

    min: float | None = None
    max_drop: float | None = None
    max: float | None = None
    max_rise: float | None = None
    # Reliability floors, used when the suite runs more than one trial: the share of
    # cases passing every trial, and the share whose trials all agree.
    min_pass_k: float | None = None
    min_consistency: float | None = None


class GateSpec(Model):
    metrics: dict[str, MetricGate] = Field(default_factory=dict)
    max_error_rate: float = 0.05
    on_inconclusive: Literal["warn", "fail"] = "warn"
    seed: int = 0
    draws: int = 20000
    # A drop blocks when P(head is worse) reaches this, after the Holm step-down.
    # 0.97 is the smallest value at which the simulation study (sim/results.md) measured a
    # wrong block in at most 5% of no-change runs, for 30 to 300 cases and 1 to 20 metrics.
    p_threshold: float = 0.97
    # Below this many shared units the comparison rule is skipped.
    min_shared_cases: int = 20


INVARIANCE_METRIC = "invariance"


class InvarianceSpec(Model):
    """Label-free invariance tests for a suite.

    ``cases`` is the JSONL of derived cases that ``kasauti perturb`` writes. They
    run beside the suite's own cases; each must produce the same value as its
    source in every output path named in ``fields``. The result is the
    ``invariance`` metric, which can be gated like any other.
    """

    cases: str
    fields: list[str]
    # Default operators for `kasauti perturb` when --ops is not given.
    ops: list[str] = Field(default_factory=list)


class SuiteConfig(Model):
    name: str
    target: TargetSpec
    cases: str
    checks: list[CheckSpec] = Field(default_factory=list)
    gate: GateSpec = Field(default_factory=GateSpec)
    # Globs of the files that decide behaviour: prompts, extraction code, model settings.
    # Empty means "unknown": every pull request runs the suite.
    fingerprint: list[str] = Field(default_factory=list)
    # Names of non-secret environment settings (a model name, a thinking level) whose
    # values change behaviour and so enter the fingerprint. Never list a secret here.
    fingerprint_env: list[str] = Field(default_factory=list)
    invariance: InvarianceSpec | None = None
    trials: int = 1
    pack: str | None = None

    @model_validator(mode="after")
    def _positive_trials(self) -> SuiteConfig:
        if self.trials < 1:
            raise ValueError("trials must be >= 1")
        return self


class KasautiConfig(Model):
    schema_version: int = SCHEMA_VERSION
    suites: list[SuiteConfig]

    @model_validator(mode="after")
    def _known_version_and_unique_names(self) -> KasautiConfig:
        check_schema_version(self.schema_version, "kasauti.yaml")
        names = [s.name for s in self.suites]
        duplicates = sorted({n for n in names if names.count(n) > 1})
        if duplicates:
            raise ValueError(f"duplicate suite name(s): {', '.join(duplicates)}")
        return self

    def suite(self, name: str) -> SuiteConfig:
        for candidate in self.suites:
            if candidate.name == name:
                return candidate
        known = ", ".join(s.name for s in self.suites) or "none"
        raise KeyError(f"no suite named {name!r}; known suites: {known}")

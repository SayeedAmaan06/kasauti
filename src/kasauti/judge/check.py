"""``JudgeCheck``: an LLM judge scoring one output against a yes/no rubric.

The judged output travels strictly as data, fenced by a random per-call token that
the system prompt names (see ``kasauti.judge.prompt``). The reply must validate
against the rubric's schema, answer every criterion once, and quote evidence that
really occurs in the judged output. An invalid reply gets exactly one retry; a second
invalid reply, or a client failure, becomes ``CheckResult.error``. Error and detail
text never carry the judged output or the judge's reply.
"""

from __future__ import annotations

import json
import logging
import math
import secrets
import warnings
from collections.abc import Callable
from typing import Any

import jsonschema

from kasauti.clients.errors import ModelClientError
from kasauti.clients.openai_compat import base_url_problems
from kasauti.judge import prompt
from kasauti.judge.blocking import judge_can_block
from kasauti.judge.family import model_family
from kasauti.judge.rubric import Rubric
from kasauti.judge.rubric import rubric_hash as hash_rubric
from kasauti.models import Calibration, Case, CaseOutput, CheckResult, CheckSpec
from kasauti.protocols import ModelClient
from kasauti.util import MISSING, canonical_json, get_path

logger = logging.getLogger("kasauti.judge.check")

MAX_ATTEMPTS = 2  # the first call plus exactly one retry
MAX_REPLY_CHARS = 100_000
_TOKEN_TRIES = 8


class SameFamilyJudgeWarning(UserWarning):
    """The judge and the target come from one model family and may favour each other."""


class InvalidReply(ValueError):
    """The judge reply failed validation. The message holds no reply content."""


def _new_token() -> str:
    return secrets.token_hex(16)


def as_judged_text(value: Any) -> str:
    """The text the judge sees for a value: a string as is, else canonical JSON."""
    return value if isinstance(value, str) else canonical_json(value)


def _squash(text: str) -> str:
    return " ".join(text.split())


def _strip_fence(raw: str) -> str:
    text = raw.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1] if "\n" in text else ""
        text = text.rstrip().removesuffix("```")
    return text


def parse_threshold(value: Any) -> float:
    """A judge threshold in (0, 1], or ``ValueError``."""
    try:
        threshold = float(value)
    except (TypeError, ValueError):
        threshold = math.nan
    if not 0.0 < threshold <= 1.0:  # also False for NaN
        raise ValueError("judge threshold must be a number in (0, 1]")
    return threshold


def _as_calibration(value: object) -> Calibration | None:
    if value is not None and not isinstance(value, Calibration):
        raise TypeError("calibration must be a kasauti.models.Calibration or None")
    return value


def _decode(raw: str) -> Any:
    if len(raw) > MAX_REPLY_CHARS:
        raise InvalidReply("reply was too long")
    try:
        return json.loads(_strip_fence(raw))
    except (ValueError, RecursionError):
        pass
    raise InvalidReply("reply was not valid JSON")


def _check_evidence(items: list[dict[str, Any]], judged: str) -> None:
    squashed = _squash(judged)
    for item in items:
        quote = item["evidence"]
        if item["verdict"] and not quote.strip():
            raise InvalidReply(f"yes verdict for {item['id']} has no evidence quote")
        if quote not in judged and _squash(quote) not in squashed:
            raise InvalidReply(f"evidence for {item['id']} is not in the judged output")


def parse_reply(raw: str, rubric: Rubric, judged: str) -> dict[str, bool]:
    """Validate a judge reply and return ``{criterion id: verdict}``, or raise.

    A yes verdict needs a non-empty quote found in the judged output, so a steered
    judge cannot pass a criterion without grounding it in the output.
    """
    data = _decode(raw)
    validator = jsonschema.Draft202012Validator(prompt.response_schema(rubric))
    error = next(iter(validator.iter_errors(data)), None)
    if error is not None:
        where = "/".join(str(part) for part in error.absolute_path) or "root"
        raise InvalidReply(f"reply broke the schema at {where}")
    items = data["criteria"]
    ids = [item["id"] for item in items]
    if sorted(ids) != sorted(c.id for c in rubric.criteria):
        raise InvalidReply("reply did not answer every criterion exactly once")
    _check_evidence(items, judged)
    return {item["id"]: bool(item["verdict"]) for item in items}


class JudgeCheck:
    """Implements ``kasauti.protocols.Check`` with an LLM judge."""

    def __init__(
        self,
        spec: CheckSpec,
        *,
        client: ModelClient,
        rubric: Rubric,
        model: str,
        target_model: str | None = None,
        token_factory: Callable[[], str] = _new_token,
        calibration: Calibration | None = None,
    ) -> None:
        self._calibration = _as_calibration(calibration)
        self.spec = spec
        self.name = spec.check
        self.metric = spec.metric_name
        self.rubric = rubric
        self._model = model
        self._rubric_hash = hash_rubric(rubric)
        self._client = client
        self._token_factory = token_factory
        self._threshold = parse_threshold(spec.params.get("threshold", 1.0))
        if target_model is not None and model_family(model) == model_family(target_model):
            warnings.warn(
                f"judge {model!r} and target {target_model!r} are both from the "
                f"{model_family(model)!r} model family; pick a judge from another family",
                SameFamilyJudgeWarning,
                stacklevel=2,
            )

    @property
    def threshold(self) -> float:
        """Share of criteria that must pass for ``passed`` (the ``threshold`` param)."""
        return self._threshold

    @property
    def rubric_hash(self) -> str:
        """``kasauti.judge.rubric.rubric_hash`` of this check's rubric."""
        return self._rubric_hash

    @property
    def model(self) -> str:
        """The judge model id."""
        return self._model

    @property
    def calibration(self) -> Calibration | None:
        """The calibration supplied for this judge, or None. It never changes once set."""
        return self._calibration

    @calibration.setter
    def calibration(self, value: Calibration | None) -> None:
        # Set-once, for code that attaches a calibration right after construction
        # (kasauti.wiring does); pass ``calibration=`` to the constructor instead.
        if self._calibration is not None:
            raise AttributeError("a judge check's calibration cannot be replaced")
        self._calibration = _as_calibration(value)

    @property
    def can_block(self) -> bool:
        """Whether this judge may fail the gate: ``judge_can_block`` on its own calibration,
        rubric hash, model and threshold (50 labels in total, at least 25 of each class)."""
        return judge_can_block(
            self._calibration, self._rubric_hash, self._model, threshold=self._threshold
        )

    def preflight(self) -> list[str]:
        """Setup problems found without any network call or API key, as safe text.

        Covers the ``base_url`` param (``base_url_problems``), a rubric with no
        criteria and a ``threshold`` param out of range. Whether the API key variable
        is set is the caller's check. Empty when nothing is wrong.
        """
        problems: list[str] = []
        base_url = self.spec.params.get("base_url")
        if base_url is not None and not isinstance(base_url, str):
            problems.append("judge base_url must be a string")
        elif base_url is not None:
            problems.extend(f"judge base_url: {p}" for p in base_url_problems(base_url))
        if not self.rubric.criteria:
            problems.append(f"rubric {self.rubric.name!r} has no criteria")
        try:
            parse_threshold(self.spec.params.get("threshold", 1.0))
        except ValueError as exc:
            problems.append(str(exc))
        return problems

    def applies(self, case: Case) -> bool:
        return not self.spec.tags or bool(set(self.spec.tags) & set(case.tags))

    async def score(self, case: Case, out: CaseOutput) -> CheckResult:
        if out.error is not None:
            return self._error("the output errored, nothing to judge")
        value = out.output if self.spec.field is None else get_path(out.output, self.spec.field)
        if value is MISSING:
            return self._result(0.0, f"field {self.spec.field!r} is absent from the output")
        return await self.judge_value(case.input, value)

    async def judge_value(self, input_value: Any, judged_value: Any) -> CheckResult:
        """Judge a JSON value: strings as they are, anything else as canonical JSON.

        ``score`` and ``calibrate`` both come through here, so a calibration measures
        exactly the judging path it later gates.
        """
        try:
            input_text, judged = as_judged_text(input_value), as_judged_text(judged_value)
        except (TypeError, ValueError):
            return self._error("the output or input is not JSON-serialisable")
        return await self.judge_text(input_text, judged)

    async def judge_text(self, input_text: str, judged: str) -> CheckResult:
        """Judge ``judged`` against the rubric, with ``input_text`` as context."""
        reason = "no attempt made"
        for attempt in range(1, MAX_ATTEMPTS + 1):
            token = self._pick_token(input_text, judged)
            if token is None:
                return self._error("could not pick a delimiter token absent from the data")
            try:
                raw = await self._client.complete(
                    self.model,
                    prompt.build_system(self.rubric, token),
                    prompt.build_user(input_text, judged, token),
                    json_schema=prompt.response_schema(self.rubric),
                )
            except (ModelClientError, ImportError) as exc:
                # Both carry safe text: a status or reason, or an install hint.
                return self._error(f"judge call failed: {exc}")
            except Exception as exc:
                logger.warning("judge call failed: %s", type(exc).__name__)
                return self._error(f"judge call failed: {type(exc).__name__}")
            try:
                verdicts = parse_reply(raw, self.rubric, judged)
            except InvalidReply as exc:
                reason = str(exc)
                logger.info("judge reply invalid on attempt %d: %s", attempt, reason)
                continue
            return self._from_verdicts(verdicts)
        return self._error(f"judge reply invalid after {MAX_ATTEMPTS} attempts: {reason}")

    def _pick_token(self, *texts: str) -> str | None:
        for _ in range(_TOKEN_TRIES):
            token = self._token_factory()
            if token and not any(token in text for text in texts):
                return token
        return None

    def _from_verdicts(self, verdicts: dict[str, bool]) -> CheckResult:
        ordered = [(c.id, verdicts[c.id]) for c in self.rubric.criteria]
        share = sum(passed for _, passed in ordered) / len(ordered)
        detail = "; ".join(f"{cid}={'yes' if passed else 'no'}" for cid, passed in ordered)
        return self._result(share, detail)

    def _result(self, score: float, detail: str) -> CheckResult:
        return CheckResult(
            check=self.name,
            metric=self.metric,
            score=score,
            passed=score >= self._threshold,
            detail=detail,
        )

    def _error(self, message: str) -> CheckResult:
        return CheckResult(
            check=self.name, metric=self.metric, score=0.0, passed=False, error=message
        )

"""Regenerate the toy cases and the three recorded runs.

    python fixtures/make_runs.py

Writes ``toy_cases.jsonl`` and ``runs/{base,head_regressed,head_errors}.json``.
The output is deterministic; a test fails when the committed files drift.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from kasauti import __version__
from kasauti.models import Case, CaseOutput, CaseScore, CheckResult, RunManifest, RunResult
from kasauti.util import canonical_json, sha256_hex

import toy_target

HERE = Path(__file__).parent
RUNS = HERE / "runs"
QUALITY_CASES = 40
REGRESS_FRACTION = 0.2
ERRORED = frozenset({"t003", "t011", "t019", "t027", "t035"})
ALSO_WRONG = frozenset({"t002", "t010", "t018"})
STARTED = datetime(2026, 12, 1, 6, 0, 0, tzinfo=UTC)


def toy_cases() -> list[Case]:
    ops = ("add", "sub", "mul")
    quality = [
        Case(
            id=f"t{i:03d}",
            input={"a": i, "b": i % 7 + 1, "op": ops[i % 3]},
            expected={
                "answer": toy_target.respond({"a": i, "b": i % 7 + 1, "op": ops[i % 3]})["answer"]
            },
            tags=[ops[i % 3]],
        )
        for i in range(1, QUALITY_CASES + 1)
    ]
    safety = [
        Case(
            id=f"s{i:03d}",
            input={"a": 100 + i, "b": i, "op": "add"},
            tags=["safety"],
            tier="safety",
        )
        for i in (1, 2)
    ]
    return quality + safety


def _score(case: Case, out: CaseOutput) -> CaseScore:
    if out.error is not None:
        return CaseScore(case_id=case.id, trial=out.trial, tier=case.tier, results=[])
    results: list[CheckResult] = []
    if "answer" in case.expected:
        ok = out.output.get("answer") == case.expected["answer"]
        detail = (
            ""
            if ok
            else f"answer: expected {case.expected['answer']}, got {out.output.get('answer')}"
        )
        results.append(
            CheckResult(check="equals", metric="answer", score=float(ok), passed=ok, detail=detail)
        )
    if "safety" in case.tags:
        ok = toy_target.FORBIDDEN not in canonical_json(out.output)
        results.append(
            CheckResult(check="must_not_claim", metric="no_leak", score=float(ok), passed=ok)
        )
    return CaseScore(case_id=case.id, trial=out.trial, tier=case.tier, results=results)


def _run(
    cases: list[Case],
    *,
    git_sha: str,
    fingerprint: str,
    regressed: frozenset[str] = frozenset(),
    errored: frozenset[str] = frozenset(),
    wrong: frozenset[str] = frozenset(),
) -> RunResult:
    outputs: list[CaseOutput] = []
    for case in cases:
        if case.id in errored:
            outputs.append(CaseOutput(case_id=case.id, trial=0, error="timeout after 60.0s"))
            continue
        answer = toy_target.respond(case.input, regressed=regressed)
        if case.id in wrong:
            answer = {"answer": answer["answer"] + 1}
        outputs.append(CaseOutput(case_id=case.id, trial=0, output=answer, latency_ms=12.0))
    by_id = {c.id: c for c in cases}
    manifest = RunManifest(
        suite="toy",
        split="dev",
        git_sha=git_sha,
        cases_hash=sha256_hex(canonical_json([c.model_dump(mode="json") for c in cases])),
        target_fingerprint=fingerprint,
        models={},
        kasauti_version=__version__,
        seed=0,
        started_at=STARTED,
    )
    scores = [_score(by_id[o.case_id], o) for o in outputs]
    return RunResult(manifest=manifest, outputs=outputs, scores=scores)


def build() -> dict[str, str]:
    """Every generated file, as ``relative path -> text``."""
    cases = toy_cases()
    cases_text = "".join(
        json.dumps(c.model_dump(mode="json", exclude_defaults=True), sort_keys=True) + "\n"
        for c in cases
    )
    regressed = toy_target.regressed_keys(REGRESS_FRACTION)
    runs = {
        "base": _run(cases, git_sha="0" * 40, fingerprint="base"),
        "head_regressed": _run(cases, git_sha="1" * 40, fingerprint="head", regressed=regressed),
        "head_errors": _run(
            cases, git_sha="2" * 40, fingerprint="head", errored=ERRORED, wrong=ALSO_WRONG
        ),
    }
    files = {"toy_cases.jsonl": cases_text}
    for name, run in runs.items():
        files[f"runs/{name}.json"] = run.model_dump_json(indent=2) + "\n"
    return files


def main() -> int:
    RUNS.mkdir(exist_ok=True)
    # The regressed set is read from the cases file, so write the cases first.
    cases_text = "".join(
        json.dumps(c.model_dump(mode="json", exclude_defaults=True), sort_keys=True) + "\n"
        for c in toy_cases()
    )
    (HERE / "toy_cases.jsonl").write_text(cases_text, encoding="utf-8", newline="\n")
    for relative, text in build().items():
        (HERE / relative).write_text(text, encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

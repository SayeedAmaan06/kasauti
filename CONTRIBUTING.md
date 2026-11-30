# Contributing to Kasauti

Thank you for helping. Kasauti is a small tool on purpose: a CI gate people can read in an
afternoon. Changes that keep it small, correct and honest about uncertainty are the most
welcome.

## Set up

```sh
uv sync
uv run pytest
```

Python 3.11 or newer. CI runs Windows, macOS and Linux on Python 3.11, 3.12 and 3.13.

## Before you open a pull request

All of these must pass:

```sh
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run python scripts/export_schemas.py --check
uv run python scripts/public_api.py --check
uv run pytest --cov=kasauti
```

- **Tests first.** Write the failing test, then the code. Coverage stays at 80% or higher.
- **Types.** `mypy --strict` clean, no `Any` where a real type is known.
- **No network in unit tests.** Use `httpx.MockTransport` or a fake `ModelClient`.
- **Seeds.** Every random choice takes a seed or a `random.Random`.
- **Cross-platform.** Open files with `encoding="utf-8"`, write with `newline="\n"`, build
  paths with `pathlib`.
- **Privacy.** No secret, case input or model output in logs or exception text.
- **Dependencies.** Five runtime dependencies. Proposing a sixth needs a decision record.

## Changing the public surface

Config keys, file formats, exported names and CLI flags are listed in
`docs/public-api.md`. If your change touches one:

1. Bump `kasauti.__version__` and `version` in `pyproject.toml`.
2. Regenerate the schemas: `uv run python scripts/export_schemas.py`.
3. Regenerate the lock: `uv run python scripts/public_api.py --write`.
4. Update `docs/public-api.md` and say what changed in the pull request.

## Decisions

Significant choices are recorded in `docs/decisions/` (context, decision, alternative,
consequences). To overturn one, add a new record that supersedes it.

## Workflows

Pin every third-party action by full commit SHA with the tag in a comment, for example
`uses: actions/checkout@<40-hex sha> # v7.0.1`. Resolve the SHA with
`gh api repos/OWNER/REPO/commits/TAG --jq .sha`. Give every workflow and job explicit
least-privilege `permissions:`, use `persist-credentials: false`, and never use
`pull_request_target`. `tests/repo/test_workflows.py` checks all of this.

## Commits

Conventional commits: `feat:`, `fix:`, `docs:`, `test:`, `refactor:`, `chore:`, `ci:`,
`perf:`.

## Security

Report vulnerabilities privately; see `SECURITY.md`.

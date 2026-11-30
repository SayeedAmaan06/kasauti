# Security policy

Kasauti runs in CI next to model API keys and posts to pull requests. We treat any way to
read a secret, change a verdict or leak case data as a security bug.

## Reporting a vulnerability

Report privately through GitHub: open the repository's **Security** tab and choose
**Report a vulnerability** (private vulnerability reporting). Do not open a public
issue, pull request or discussion for a suspected vulnerability.

Please include the affected version, how to reproduce it, and what an attacker gains.
Leave real API keys and real case data out of the report.

What to expect:

- An acknowledgement within 5 working days.
- An assessment and a planned fix date within 14 days.
- A fix released as a patch version, a GitHub security advisory, and credit if you want it.

## Supported versions

| Version | Supported |
| --- | --- |
| 0.1.x | Yes |
| Older | No |

Before 1.0 only the latest minor release gets security fixes.

## Threat model for CI

The gate runs untrusted code paths (the pull request's prompts and target code) in a job
that may hold model API keys. These rules keep the keys and the case data in place.

- **Environment allowlist.** A target sees only the environment variables named in its
  `env` list in `kasauti.yaml`. Nothing else from the CI environment, including
  `GITHUB_TOKEN`, is passed to a target process. Header values may reference allowed
  variables only.
- **No stored stderr.** A target's stderr is never written to run files, caches, logs or
  comments, because that is where stack traces print secrets. An error records the first
  200 characters of non-JSON stdout, not stderr.
- **No secrets or case data in logs.** No API key, case input or model output appears in
  log lines or exception text. Pull-request comments carry aggregates only:
  `show_inputs` is off by default.
- **Fork pull requests run from cache only.** GitHub gives fork pull requests no
  secrets. The gate runs them with `--replay` against the output cache; a cache miss
  ends as `error` with a note asking a maintainer to re-run, and never as a pass.
- **No `pull_request_target`.** No workflow in this repository, and no workflow the
  Action documents, uses `pull_request_target`, so fork code never runs with write
  tokens or secrets. A test enforces this.
- **Least-privilege tokens.** Every workflow sets read-only `permissions:` at the top and
  widens them per job only where needed (`pull-requests: write` for the comment,
  `security-events: write` for code scanning, `id-token: write` for trusted
  publishing, build provenance and publishing OpenSSF Scorecard results). Checkouts use `persist-credentials: false`.
- **Pinned actions.** Every third-party action is pinned by full commit SHA with the tag
  in a comment. Dependabot proposes updates; a test fails on an unpinned `uses:`.
- **Supply chain.** Five runtime dependencies. LiteLLM is an optional extra with an exact
  pin, installed with `--require-hashes`, after its malicious PyPI releases in 2026.
  Releases use PyPI trusted publishing (no long-lived token) and ship a bill of
  materials and build provenance.
- **Repository scanning.** CodeQL, dependency review, OpenSSF Scorecard and a
  secret-scanning workflow run on this repository.

Out of scope: a target you configure yourself that leaks its own secrets, and model
providers changing behaviour under the same model name (the gate limits this by running
base and head in the same job on the same day).

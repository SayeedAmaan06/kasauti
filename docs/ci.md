# Running Kasauti in CI

Kasauti ships as a composite GitHub Action (`action.yml` at the repository root) and a
reusable workflow (`.github/workflows/gate.yml`) that wraps it. Most repositories only need
the reusable workflow.

## The caller workflow

Add this file to your repository as `.github/workflows/eval.yml`, with the suite name from
your `kasauti.yaml`. Pin the workflow by full commit SHA, with the release tag in a comment:

```yaml
name: eval
on:
  pull_request:
  push:
    branches: [main]
permissions:
  contents: read
jobs:
  kasauti:
    uses: SayeedAmaan06/kasauti/.github/workflows/gate.yml@<release commit sha> # v0.1.0
    permissions: {contents: read, pull-requests: write}
    with: {suite: support-bot}
    secrets: {OPENAI_API_KEY: "${{ secrets.OPENAI_API_KEY }}"}
```

On a pull request this runs the suite on the base and head commits and upserts one sticky
comment. On a push to `main` it runs the dev and holdout splits and writes the gap to the
job summary. Pull requests never load holdout cases.

Optional inputs: `config` (default `kasauti.yaml`), `trials`, `working-directory`,
`python-version`, `show-inputs` (default false) and `setup-command`, a shell command you
trust that installs what your target needs (for example `pip install -r requirements.txt`).
The workflow checks out the Action at the same commit you called it at; set `kasauti-ref`
and `kasauti-repository` only if you run a fork of Kasauti.

To use the Action directly in your own job instead:

    - uses: actions/checkout@<sha> # with persist-credentials: false
    - uses: SayeedAmaan06/kasauti@<release commit sha> # v0.1.0
      with:
        suite: support-bot

The Action needs the base commit reachable: it fetches it if the checkout is shallow.

## Permissions

| Job | Permissions | Why |
| --- | --- | --- |
| Pull-request gate | `contents: read`, `pull-requests: write` | Read the code; write the one sticky comment |
| Holdout on `main` | `contents: read` | Read the code; the result goes to the job summary |

Nothing else is requested. Set `permissions: contents: read` at the top of the caller
workflow, as above, and widen it only on the job that calls the gate. Never trigger the gate
with `pull_request_target`: that would run fork code with a write token and your secrets.

## Secrets

Secrets are passed by name, never with `secrets: inherit`. The reusable workflow accepts:

- `OPENAI_API_KEY` and `ANTHROPIC_API_KEY`, given only to the steps that run Kasauti.
- `KASAUTI_ENV`, any further secrets as `NAME=value` lines, exported after `setup-command`
  has run. Each value is masked in logs. Names that could change how the runner, a shell,
  an interpreter, a package tool or TLS behave, or where API traffic goes (`PATH`,
  `GITHUB_*`, `LD_*`, `BASH_*`, `PYTHON*`, `UV_*`, `PIP_*`, `*_PROXY`, `*_BASE_URL`,
  `SSL_*`, `KASAUTI_*` and similar), are refused, as is a carriage return inside a line.

`setup-command` runs with no secrets in its environment. On a pull request from this
repository it still runs the pull request's own files (for example its
`requirements.txt`), so treat it like any other pull-request code.

A target process still sees only the variables named in its `env` list in `kasauti.yaml`.
`GITHUB_TOKEN` is given to Kasauti only when it will post the comment, and never to a target.

Run files and reports are uploaded as artifacts. On a public repository anyone signed in
to GitHub can download them, so keep `show-inputs` off unless your cases are public.

## Fork pull requests

GitHub gives pull requests from forks no secrets and a read-only token. The Action detects
them (the head repository differs from this repository) and then:

- runs `kasauti ci --replay`: outputs come from the output cache only, no model is called;
- restores the cache but never saves it, so a fork cannot write cache entries;
- posts no comment; the report goes to the job summary only.

The same rules apply to every run the Action cannot trust with secrets. It fails closed:
only pushes, manual and scheduled runs, and pull requests from this repository's own
branches are trusted. Dependabot pull requests (which get no secrets) and any other event
run the fork path. The `replay` output says which path ran.

A cache miss ends as `error`, never as a pass, and the job summary asks a maintainer to
re-run. To produce the missing outputs, a maintainer pushes the contributor's commits to a
branch in this repository (or opens a pull request from one), which runs with secrets and
fills the cache.

## The output cache

Kasauti caches every target output by **fingerprint, case and trial**. The fingerprint is
a hash of the files named under `fingerprint` in the suite, so an output is reused only
while the prompts, code and model settings that produced it are unchanged. An unchanged
base costs nothing after its first run.

In CI the cache directory (`.kasauti/cache` next to `kasauti.yaml`) is stored with
`actions/cache`:

- The key is `kasauti-<os>-<scope>-<run id>-<attempt>`, where `scope` hashes the working
  directory, the config path and the suite name. Every run saves a new entry.
- Restores use the prefix `kasauti-<os>-<scope>-`, so a run takes the newest entry it may
  read. GitHub lets a pull request restore entries saved on its own branch and on the base
  branch, so the holdout job's dev run on `main` warms the cache for every pull request.
- The base and head sides share one cache directory: the base worktree links to the head's.
- Entries are written by pull requests from this repository and by pushes to `main`, and
  never written by forks.
- On `main` the cache is saved after the dev run and before the holdout run, so holdout
  outputs never enter a cache that pull requests restore. The holdout run file is not
  uploaded either: only the gap table in the job summary is published.
- If the runner cannot make a symlink, the base side reads a copy of the cache, and base
  outputs made in that run are not saved.

GitHub evicts entries that have not been used for seven days, and the oldest entries once a
repository passes its cache quota.

## What runs where

1. The Action installs Kasauti from its own checkout, so the Action version is the code
   version.
2. It checks out the base commit into a second git worktree under the runner's temp
   directory.
3. It restores the cache and runs
   `kasauti ci --suite NAME --base-dir DIR [--replay] [--trials N] [--comment --pr N]`.
4. It saves the cache (not on forks), uploads `.kasauti/out` (run files, comparison and
   reports) as an artifact, and exits with the gate's code: 0 pass or warn, 1 fail, 2 error.

## Releases

A `v*` tag runs `.github/workflows/release.yml`: it checks that the tag, `kasauti.__version__`
and the `pyproject.toml` version agree, builds with `uv build`, writes a CycloneDX bill of
materials, attests build provenance and publishes through PyPI trusted publishing from the
`pypi` environment. No PyPI token is stored anywhere. The PyPI project must list this
repository, the `release.yml` workflow and the `pypi` environment as a trusted publisher.
The tagged commit must be on `main`. Give the `pypi` environment required reviewers and
protect `v*` tags, so a write collaborator alone cannot publish.

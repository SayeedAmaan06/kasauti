# Running Kasauti in CI

Kasauti ships as a composite GitHub Action (`action.yml` at the repository root) and a
reusable workflow (`.github/workflows/gate.yml`) that wraps it. Most repositories only need
the reusable workflow. Read `SECURITY.md` for the trust model behind the rules below.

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

The workflow supports two events: `pull_request`, and `push` to `refs/heads/main`. On any
other event (`merge_group`, `workflow_dispatch`, `schedule`, a push to another branch) its
`unsupported-event` job fails with an error naming the event, so a caller never gets a
green run in which nothing was gated. Trigger the caller workflow on those two events only.

A suite with no holdout cases is not a failure on `main`: `kasauti run --split holdout`
exits 2 with `no cases ran: this suite has no holdout cases`, and the holdout job prints
that as a notice and skips the gap table. The base checkout is held to the same rules as head: a
base config or cases file that exists but cannot be loaded, or a base `fingerprint` glob
that matches no file, ends the job as `error`. A pull request that fixes such a problem
on `main` therefore shows `error` until it merges. Any other `kasauti run` failure, including
`no cases ran: suite '<name>' has no dev cases`, fails the job.

Optional inputs: `config` (default `kasauti.yaml`), `trials`, `working-directory`,
`python-version`, `show-inputs` (default false), `upload-artifacts` (see below) and
`setup-command`, a shell command you trust that installs what your target needs (for
example `pip install -r requirements.txt`). The workflow checks out the Action at the same
commit you called it at; set `kasauti-ref` and `kasauti-repository` only if you run a fork
of Kasauti.

**The base side needs your target's dependencies too.** The gate checks the base commit
out into its own directory under `$RUNNER_TEMP` and runs the target there. `setup-command`
runs once, in your checkout, so what it installs there (a `node_modules` directory, a
local virtual environment) is not in the base directory. A Python target is unaffected
when its dependencies are installed into the environment Kasauti runs in. For a Node
target, make the packages resolvable from the base directory as well, for example by
linking `node_modules` into `$RUNNER_TEMP` at the end of `setup-command`
(`ln -s "$PWD/node_modules" "$RUNNER_TEMP/node_modules"`), and start the target with
`node --import tsx ...` rather than `npx`, which can try to download a missing package.
The base side then runs on the head's installed packages: a dependency bump is not
compared, only your own code is.

The workflow has one output, `verdict` (`pass`, `warn`, `fail` or `error`), from the
pull-request job. A `warn` leaves the job green; the gate step also prints it as a warning
annotation, and a caller job can read `needs.kasauti.outputs.verdict` to act on it.

To use the Action directly in your own job instead:

    - uses: actions/checkout@<sha> # with persist-credentials: false
    - uses: SayeedAmaan06/kasauti@<release commit sha> # v0.1.0
      with:
        suite: support-bot

The Action needs the base commit reachable: it fetches it if the checkout is shallow. Its
outputs are `exit-code`, `verdict` and `replay`.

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

Every secret expression in the workflow, including the `KASAUTI_ENV` export, is empty for
Dependabot (by actor or by pull-request author) and for pull requests from forks, so those
runs hold no secret even if one is passed some other way.

A `command` or `http` target sees only the variables named in its `env` list in
`kasauti.yaml`. A `python` target or a `custom` check runs inside the Kasauti process and
sees everything that process sees.

## The setup command and the deny list

`setup-command` runs before any step that holds a secret, with no secrets in its
environment. On a pull request from this repository it still runs the pull request's own
files (for example its `requirements.txt`), so treat it like any other pull-request code.

A step records the deny-listed variables before the setup command, and a step after it
fails the job if the setup command added, changed or removed any of them through
`GITHUB_ENV`. Names already set by the runner (a self-hosted runner's proxy, for example)
are fine as long as the setup command leaves them alone. The deny list, matched without
regard to case:

- prefixes `LD_`, `DYLD_`, `GIT_`, `PYTHON`, `PERL`, `RUBY`, `NODE_`, `JAVA`, `_JAVA`,
  `SSL_CERT_`, `OPENSSL_`, `CURL_`, `UV_`, `PIP_`, `NPM_`, `BASH_`, `XDG_`, `MALLOC_`,
  `KASAUTI_`;
- suffixes `_PROXY` (so `HTTPS_PROXY`, `https_proxy`, `ALL_PROXY`), `_CA_BUNDLE`,
  `_BASE_URL`, `_API_BASE`, `_API_HOST`, `_ENDPOINT`;
- the names `ENV`, `SHELL`, `HOME`, `TMPDIR`, `NETRC`, `SSLKEYLOGFILE`,
  `JDK_JAVA_OPTIONS`, `DOTNET_STARTUP_HOOKS`, `SHELLOPTS`, `BASHOPTS`, `PROMPT_COMMAND`,
  `PS4`, `IFS`, `CDPATH`, `GCONV_PATH`, `LOCPATH` and `NLSPATH`.

So `HTTPS_PROXY`, `SSL_CERT_FILE`, `LD_PRELOAD`, `BASH_ENV`, `PYTHONPATH` and
`NODE_OPTIONS` written by the setup command all stop the job. The check does not look at
`PATH` additions, `GITHUB_*` names or files the setup command writes into the target's
virtual environment, so it catches simple poisoning only. The reusable workflow checks out
the Kasauti Action after the setup command has finished, so the setup command cannot
rewrite it.

## How Kasauti is installed

The Action and the holdout job never install an unhashed package. They export Kasauti's
runtime dependencies from the Action's own `uv.lock`
(`uv export --locked --no-emit-project --no-dev --format requirements-txt`, which carries
hashes) and install them with `--require-hashes`; they build Kasauti with the build
backend in `requirements/build.txt`, also installed with `--require-hashes`, and no build
isolation; and they install the built wheel with `--no-deps`. The commands run from the
runner's temp directory, so a `uv.toml` in your checkout does not change them. When a
virtual environment is active (the reusable workflow activates one for the target),
Kasauti goes into it, and its locked dependency versions are reinstalled there, replacing
any other versions. Other packages in that environment are not checked. Otherwise Kasauti gets a
virtual environment of its own and only the `kasauti` command goes on `PATH`.

## Fork pull requests

GitHub gives pull requests from forks no secrets and a read-only token. The Action detects
them (the head repository differs from this repository) and then:

- runs `kasauti ci --replay`: outputs come from the output cache only, no model is called,
  and the cases, checks, trials and gate come from the base config;
- restores the cache but never saves it, so a fork cannot write cache entries;
- posts no comment and uploads no artifact; the report goes to the job summary only.

The same rules apply to every run the Action cannot trust with secrets. It fails closed:
only pushes, manual and scheduled runs, and pull requests from this repository's own
branches are trusted. Dependabot pull requests and any other event run the fork path. The
`replay` output says which path ran.

A cache miss ends as `error`, never as a pass, and the job summary asks a maintainer to
re-run. To produce the missing outputs, a maintainer pushes the contributor's commits to a
branch in this repository (or opens a pull request from one), which runs with secrets and
fills the cache.

A fork's verdict is advisory. A fork pull request runs the workflow file from the fork, so
the fork can change or skip the gate. A binding gate needs a required workflow owned by
the base repository: an organization ruleset with the **Require workflows to pass before
merging** rule that points at a workflow file the pull request cannot edit. A required
status check alone is not enough, because a fork's workflow can report a check with the
same name.

## Artifacts

The run files and reports in `.kasauti/out` (`base.json`, `head.json`, `cmp.json`,
`report.md`, `report.json`) are uploaded as an artifact when `upload-artifacts` is on. The
run files contain model outputs and the prompts sent to the model (`trace.args` of each
`llm_call` event), whatever `show-inputs` says. `upload-artifacts` takes `true` or
`false`; empty (the default) means `true` on a private repository and `false` on a public
one, where anyone signed in to GitHub could download them. Runs without secrets never
upload. On `main` the same input controls the dev run file; the holdout run file is never
uploaded.

## The output cache

Kasauti caches every target output by **fingerprint, case and trial**. The fingerprint is
a hash of the files named under `fingerprint` in the suite, so an output is reused only
while the prompts, code and model settings that produced it are unchanged. An unchanged
base costs nothing after its first run. A change to a file outside the `fingerprint` globs
ends as "no behaviour files changed", so list every file that affects the output.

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
  uploaded either: only the gap table in the job summary is published. The table is
  informational: per metric and split it gives n, the mean, a 95% Wilson interval for
  pass-or-fail metrics and the number of errored outputs.
- If the runner cannot make a symlink, the base side reads a copy of the cache, and base
  outputs made in that run are not saved.

GitHub evicts entries that have not been used for seven days, and the oldest entries once a
repository passes its cache quota.

## Flaky targets

A target call that fails is retried `TargetSpec.retries` times (default 2, set `retries`
on the target to change it). A failure that survives its retries is an errored output; on a
safety case that ends the run as `error`, not a pass, and the run should be re-run.

## What runs where

1. The Action installs Kasauti from its own checkout with hashed dependencies, so the
   Action version is the code version.
2. It checks inputs, decides whether the run is trusted, and checks out the base commit
   into a second git worktree under the runner's temp directory. A committed symlink at
   `.kasauti`, `.kasauti/out` or the cache directory stops the job.
3. It restores the cache and runs
   `kasauti ci --suite NAME --base-dir DIR --no-comment [--replay] [--trials N]`. This
   step gets a blank `GITHUB_TOKEN`: the gate process never holds the comment token. It
   records the exit code and the `verdict`, and prints a warn, fail or error verdict as an
   annotation after its output.
4. A separate step, the only step given `GITHUB_TOKEN`, runs
   `kasauti comment --report .kasauti/out/report.md --suite NAME --pr N` to upsert the
   sticky comment. It runs whatever the verdict, never on a fork or Dependabot run, and only
   when `comment` is on and the run is a pull request. A failure to comment is a warning and
   never changes the job's result. This keeps the token out of the gate process; code the
   gate ran can still change files this step uses later in the same job (see `SECURITY.md`).
5. It saves the cache (not on forks), uploads `.kasauti/out` when `upload-artifacts` is on,
   and exits with the gate's code: 0 pass or warn, 1 fail, 2 error.

## Releases

A `v*` tag runs `.github/workflows/release.yml`, and only in `SayeedAmaan06/kasauti`. It
checks that the tagged commit is on `main` and that the `ci` workflow passed on it, that the
tag, `kasauti.__version__` and the `pyproject.toml` version agree, and builds with the
hashed build backend. The build step hashes `dist/` before any third-party step runs, and
the build job writes a CycloneDX bill of materials and hands sha256 manifests of every file
to the later jobs; the publish job checks the downloaded files against that
manifest, attests build provenance and the bill of materials for the wheel and the source
distribution, and publishes through PyPI trusted publishing from the `pypi` environment. A
last job attaches the files and the bill of materials to the GitHub release. No PyPI token
is stored anywhere. The PyPI project must list this repository, the `release.yml` workflow
and the `pypi` environment as a trusted publisher.

The `pypi` environment needs required reviewers, and `v*` tags should be protected, so a
write collaborator alone cannot publish. Both are a repository setting that nobody can
enforce from code: no workflow file can check them, so a maintainer must set them in the
repository settings and keep them set.

# Security policy

Kasauti runs in CI next to model API keys and posts to pull requests. We treat any way to
read a secret, change a verdict or leak case data beyond what this page describes as a
security bug.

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

## Trust model

The gate runs the code a pull request brings (its prompts, its target code, its
`kasauti.yaml`) in a job that may hold model API keys. Kasauti's guards are defence in
depth, not a sandbox: they stop accidents and narrow what a mistake exposes, and the
sections below say where each one ends.

### Same-repository pull requests

A pull request from a branch of this repository can edit `kasauti.yaml`, the cases, the
target code and the workflow itself. Its author is therefore trusted with the job's
secrets, as in any CI that runs pull-request code. Give write access only to people you
would give the API keys to.

### Fork pull requests are advisory

GitHub gives pull requests from forks no secrets and a read-only token, and the gate runs
them with `--replay` from the output cache: no model is called, a cache miss ends as
`error`, the cache is never saved and no comment is posted. In replay mode `kasauti ci`
takes the cases, checks, invariance block, trials and gate from the base config and uses
the head only for the files the fingerprint hashes.

None of that makes a fork's verdict binding. A fork pull request runs the workflow file
from the fork, so the fork can change or remove the gate step and report whatever result
it likes. No code in this repository can prevent that. Treat a fork's verdict as advisory.

### Making the gate binding

A binding gate needs a required workflow owned by the base repository: a workflow the pull
request cannot edit, run by GitHub whatever the pull request's own workflow files say.
On GitHub this is a ruleset with the **Require workflows to pass before merging** rule
(an organization ruleset), pointing at a workflow file in a repository the organization
controls and pinned to a commit or branch the pull-request author cannot push to. A
required status check alone is not enough, because a fork's own workflow can produce a
check with the same name. Where rulesets with required workflows are not available, a
maintainer reviews the workflow diff of every fork pull request and re-runs the gate from
a branch of this repository before merging.

### The environment allowlist

A `command` or `http` target sees only the environment variables named in its `env`
list in `kasauti.yaml`; header values may reference allowed variables only; `GITHUB_TOKEN`
and `ACTIONS_*` cannot be listed. This is a guard against accidental leaks, not a
boundary: the list is read from a config the pull request can edit, so a pull request can
add any name to it.

### Code that runs inside Kasauti

`python` targets and `custom` checks run inside the Kasauti process with its environment,
which holds every secret the step was given. The allowlist does not apply to them.

### Background processes

A target can start a process that outlives its call. Such background processes keep the
allowlisted secrets in their environment until they exit or the runner shuts down. On
GitHub-hosted runners that is the end of the job; a persistent self-hosted runner may keep
them longer.

### The comment token

The gate process never holds the comment token in its environment. The Action runs
`kasauti ci` with `--no-comment` and a blank `GITHUB_TOKEN`; a separate step, the only one
given `GITHUB_TOKEN`, runs `kasauti comment` to post the sticky comment, with the model
keys blanked. The comment step never runs on a fork or Dependabot run, and its failure is
a warning that does not change the job's result. The step that checks out the base commit
uses the same token only to let `git fetch` read the repository.

This separation keeps the token out of the process that runs pull-request code; it is not
a boundary against that code. Code the gate runs (a `python` target, a `custom` check, a
`command` target) can write `GITHUB_ENV` and `GITHUB_PATH` or change files in the virtual
environment, and the comment step runs afterwards in the same job, so such code can reach
the token. That token carries `contents: read` and `pull-requests: write`; the model keys
are worth more and the gate step holds them anyway.

### Dependabot

Dependabot pull requests are treated like forks: the Action replays from the cache and
posts no comment, and every secret expression in the reusable workflow, including the
`KASAUTI_ENV` export, is empty for Dependabot (by actor or by pull-request author) and for
fork pull requests.

### The setup command and the environment

`setup-command` runs before any step that holds a secret, and the reusable workflow checks
out the Kasauti Action only after it has finished, so it cannot rewrite the Action.
Afterwards a check fails the job if a name on the deny list in `docs/ci.md` (proxies,
certificate bundles, `LD_*`, `BASH_*`, `PYTHON*`, `NODE_*`, `HOME`, `XDG_*`, `*_BASE_URL`,
`*_ENDPOINT` and similar) was added, changed or removed through `GITHUB_ENV`. This catches
simple poisoning only: it does not inspect `PATH` additions, `GITHUB_*` names, background
processes the setup command leaves running, or files it writes into the target's virtual
environment, which later steps load. Treat `setup-command` and what it installs as
trusted code.

## Artifacts hold case data

The Action uploads `.kasauti/out` as an artifact when `upload-artifacts` is on (the
default on a private repository, off on a public one, never on a run without secrets).
Those run files contain model outputs and the prompts sent to the model (`trace.args` of
each `llm_call` event), whatever `show-inputs` says. On a private repository the artifacts
therefore hold case data, readable by anyone with read access. On a public repository
anyone signed in to GitHub can download artifacts, so leave `upload-artifacts` off unless
your cases are public. A fork run restores the output cache, and because it runs its own
workflow file it can print or upload the replayed outputs it restored.

## The fingerprint decides what counts as a change

The output cache and the "no behaviour files changed" shortcut are keyed on the
fingerprint: the files named by the suite's `fingerprint` globs, the target settings and
the suite name. A change to a file outside the `fingerprint` globs that alters behaviour
(a helper module, a dependency) ends as "no behaviour files changed" and a pass with no
target calls. List every file that affects the target's output. A glob that matches no file is a config
error in `kasauti run` and `kasauti ci`, and the shortcut also compares the source of a
`python` target's module and of every `custom` check, and the rubric and calibration
files, but it cannot see an imported helper or a dependency. A `python` target or `custom`
check whose module is not a file under the config directory turns the shortcut off.

## Other measures

- **No stored stderr.** A target's stderr is not written to run files, caches, logs or
  comments. An error records the first 200 characters of non-JSON stdout instead.
- **Logs and comments.** Kasauti does not log API keys, case inputs or model outputs.
  Comments carry aggregates unless `show-inputs` is on.
- **No `pull_request_target`.** No workflow in this repository, and no workflow the Action
  documents, uses `pull_request_target`. A test enforces this.
- **Least-privilege tokens.** Every workflow sets read-only `permissions:` at the top
  (`scorecard.yml` uses `read-all`, read-only but broad) and
  widens them per job only where needed: `pull-requests: write` for the comment,
  `security-events: write` for code scanning, `actions: read` for the release's check that
  `ci` passed, `id-token: write` and `attestations: write` for publishing and attesting,
  and `contents: write` for the job that creates the GitHub release. Checkouts use
  `persist-credentials: false`.
- **Pinned actions.** Every third-party action is pinned by full commit SHA with the tag in
  a comment. A test fails on an unpinned `uses:`.

## Installs

The Action and the holdout job install Kasauti's runtime dependencies from a hashed export
of the Action's own `uv.lock` with `--require-hashes`, build Kasauti with the build backend
pinned by hash in `requirements/build.txt` and no build isolation, and install Kasauti
itself with `--no-deps`. Kasauti's locked dependencies are reinstalled even when the target's
virtual environment already holds them. Packages your `setup-command` installs are yours
and are not checked by Kasauti, and neither is anything else already in that environment.
uv itself and the Python it downloads come from `astral-sh/setup-uv`, pinned by commit but
not by a checksum Kasauti verifies. Kasauti has five runtime dependencies; the optional `litellm` extra is
pinned to an exact version, and you should install it with `--require-hashes`.

## Releases

A `v*` tag publishes only from this repository, only for a commit on `main` with a
successful push run of the `ci` workflow (other checks are not consulted). The build job,
which has no OIDC token, builds with the hashed build backend and hashes `dist/` in the
same step, before the third-party SBOM tool runs; it checks `dist/` again after that tool,
writes a CycloneDX bill of materials, and hands the sha256 manifests to the later jobs,
which refuse any file that does not match. The manifest covers tampering after the build
step, not a compromised build backend or runner. The publish job attests build
provenance for the wheel and the source distribution, attests the bill of materials for
them, and publishes through PyPI trusted publishing with no stored token. The bill of
materials is attached to the GitHub release.

The release does not attest that the code was reviewed, that the bill of materials is
complete, or anything about the dependencies a user's installer resolves. The `pypi`
environment must have required reviewers, and `v*` tags should be protected; both are
repository settings that no workflow file can enforce, so check them in the repository
settings.

## Repository scanning

CodeQL, dependency review, OpenSSF Scorecard, actionlint and a secret-scanning workflow
run on this repository.

Out of scope: a target you configure yourself that leaks its own secrets, and model
providers changing behaviour under the same model name (the gate limits this by running
base and head in the same job on the same day).

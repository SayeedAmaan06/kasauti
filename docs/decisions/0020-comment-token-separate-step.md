# 0020. The gate process never holds the comment token

- Status: accepted
- Date: 2026-12-01
- Source: `AGENTS.md`, "Decisions after the Wave 2 review"; `SECURITY.md`, "The comment token"; commits `caa3039` and `a5480c2`

## Context

The plan's CI flow has one step that "compares, applies the gate, updates one sticky comment and sets the exit code", using `GITHUB_TOKEN`. That step also runs the pull request's target code, which could read the token from its environment.

## Decision

In the Action, `kasauti ci` runs with `--no-comment` and a blank `GITHUB_TOKEN`. A separate step runs `kasauti comment --report FILE --suite NAME --pr N`, is the only step given `GITHUB_TOKEN`, has the model keys blanked, never runs on a fork or Dependabot run, and its failure is a warning that does not change the job's result. `kasauti ci --comment` stays for local and non-Action use.

## Alternative

The plan's single step that runs the suite and posts the comment with the token in its environment.

## Consequences

The token is out of the process that runs pull-request code. This is not a boundary against that code: it can write `GITHUB_ENV` or `GITHUB_PATH`, or change the virtual environment, and so reach the later comment step. The token carries only `contents: read` and `pull-requests: write`. The command line gained `kasauti comment`, which the frozen command list in `AGENTS.md` did not have.

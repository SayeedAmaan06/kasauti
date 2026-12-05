# 0027. HTTP clients ignore proxy environment variables

- Status: accepted
- Date: 2026-12-01
- Source: `src/kasauti/clients/openai_compat.py`; `src/kasauti/targets/http.py`; `src/kasauti/targets/openai.py`; `src/kasauti/commands_comment.py`; commit `53489e1`

## Context

httpx reads proxy and CA variables (`HTTPS_PROXY`, `ALL_PROXY`, `SSL_CERT_FILE` and similar) and `.netrc` from the environment by default. In a CI job, earlier steps or pull-request code can set those through `GITHUB_ENV`, and a proxy chosen that way would see, or a `.netrc` entry would replace, the API key that every keyed request carries. The plan does not address this.

## Decision

The judge client, the `http` and `openai` targets and the comment poster create their `httpx.AsyncClient` with `trust_env=False`: no proxy, CA bundle or `.netrc` credentials from the environment.

## Alternative

httpx's default, which honours the environment.

## Consequences

A keyed request cannot be redirected through an environment variable. A runner that can reach the model only through a proxy set in the environment cannot use these clients as shipped. The Action's deny-list check in `docs/ci.md` separately fails the job when `setup-command` changes a `*_PROXY` variable. `command` targets are separate processes and are not covered by this setting.

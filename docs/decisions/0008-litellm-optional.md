# 0008. LiteLLM is optional, not in the default install

- Status: proposed (from the v0.1 plan, awaiting approval)
- Date: 2026-11-30
- Source: `docs/superpowers/plans/2026-11-30-kasauti-v0.1.md`, "Decisions and next steps"

## Context

LiteLLM shipped malicious PyPI releases twice in 2026 (1.82.7 and 1.82.8 in March, 1.107.0 on 21 Oct). Kasauti runs in CI next to API keys.

## Decision

The default install has five runtime dependencies and a built-in OpenAI-compatible client over httpx. LiteLLM is the optional `kasauti[litellm]` extra with an exact pin, installed with `--require-hashes`.

## Alternative

Depend on it directly, pinned.

## Consequences

The default install stays small enough to read in an afternoon. The built-in client covers OpenAI, Gemini's compatible endpoint, OpenRouter, Ollama and any LiteLLM proxy. Users of the extra take on the exact pin and hash checking.

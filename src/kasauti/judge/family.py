"""Map a model id to its family, so a judge is not graded by its own kin."""

from __future__ import annotations

import re

# Searched in order; a family matches when a pattern starts a segment of the id.
_FAMILIES: tuple[tuple[str, str], ...] = (
    ("openai", r"(?:gpt|chatgpt|o\d|davinci|text-embedding)"),
    ("anthropic", r"claude"),
    ("google", r"(?:gemini|gemma|palm|bison)"),
    ("meta", r"llama"),
    ("mistral", r"(?:mistral|mixtral|codestral|ministral|magistral|pixtral)"),
    ("qwen", r"(?:qwen|qwq)"),
    ("deepseek", r"deepseek"),
    ("cohere", r"(?:command|aya)"),
    ("xai", r"grok"),
    ("microsoft", r"phi-?\d"),
)
_SEGMENT_START = r"(?:^|[/.:_ ])"
# Routing prefixes that name the vendor even when the model name itself is unknown.
_PROVIDERS: dict[str, str] = {
    "openai": "openai",
    "azure": "openai",
    "anthropic": "anthropic",
    "gemini": "google",
    "vertex_ai": "google",
    "google": "google",
    "mistral": "mistral",
    "deepseek": "deepseek",
    "cohere": "cohere",
    "xai": "xai",
}


def model_family(model_id: str) -> str:
    """The family of ``model_id``: ``openai``, ``anthropic``, ``google`` and so on.

    Provider prefixes (``openai/``, ``us.anthropic.``) are tolerated. An unknown id
    falls back to its first name token, so two unknown ids from one vendor still match.
    """
    name = model_id.strip().lower()
    for family, pattern in _FAMILIES:
        if re.search(_SEGMENT_START + pattern, name):
            return family
    if "/" in name and name.split("/", 1)[0] in _PROVIDERS:
        return _PROVIDERS[name.split("/", 1)[0]]
    last = name.rsplit("/", 1)[-1]
    return re.split(r"[-:._ ]", last, maxsplit=1)[0] or name

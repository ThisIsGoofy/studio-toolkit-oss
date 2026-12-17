"""Model provider identity: one canonical name per provider, from a documented alias table.

A plain string compare is not enough: "Claude Code" and "anthropic" are the same provider, and
"gpt" and "OpenAI" are too. Names are lower-cased, and runs of spaces, hyphens, underscores and
dots become one space, before lookup. A name not in the table is unknown (None): an unknown
provider can never support a cross-provider claim. Add a provider here, with its aliases, only
from the provider's own naming.
"""
from __future__ import annotations

import re

ALIASES = {
    "anthropic": ("anthropic", "anthropic pbc", "claude", "claude code", "claude ai"),
    "openai": ("openai", "open ai", "codex", "openai codex", "chatgpt", "gpt"),
    "google": ("google", "google deepmind", "deepmind", "gemini", "google gemini"),
    "meta": ("meta", "meta ai", "llama"),
    "mistral": ("mistral", "mistral ai"),
    "xai": ("xai", "x ai", "grok"),
    "deepseek": ("deepseek",),
    "alibaba": ("alibaba", "qwen"),
    "human": ("human", "person"),
}
_LOOKUP = {alias: canon for canon, names in ALIASES.items() for alias in names}


def normalise(name: object) -> str:
    return re.sub(r"[\s\-_.]+", " ", str(name or "")).strip().lower()


def canonical(name: object) -> str | None:
    """The canonical provider for a name, or None when it is not in the table."""
    return _LOOKUP.get(normalise(name))


def table_text() -> str:
    return "; ".join(f"{c}: {', '.join(n)}" for c, n in ALIASES.items())

"""
AgentProbe -- LLM client (Groq or OpenAI)

Both providers speak the OpenAI Chat Completions API, so one client covers both.

Env:
  LLM_PROVIDER    groq | openai. Empty = whichever key is set (Groq first).
  GROQ_API_KEY    free at console.groq.com
  OPENAI_API_KEY  platform.openai.com (paid API credits)
  LLM_MODEL       optional comma-separated override, first = primary, rest = fallbacks

OpenAI models must be non-reasoning chat models (e.g. gpt-4.1-mini, gpt-4o-mini):
callers send temperature and a small max_tokens budget, which reasoning models reject.
"""

from __future__ import annotations

import os
from typing import Optional

from openai import AsyncOpenAI

_PROVIDERS = {
    "groq": {
        "base_url": "https://api.groq.com/openai/v1",
        "key_env": "GROQ_API_KEY",
        # gpt-oss replaced llama-3.3-70b-versatile / llama-3.1-8b-instant (deprecated 08/16/26)
        "models": ["openai/gpt-oss-120b", "openai/gpt-oss-20b"],
    },
    "openai": {
        "base_url": None,  # SDK default (api.openai.com)
        "key_env": "OPENAI_API_KEY",
        "models": ["gpt-4.1-mini", "gpt-4o-mini"],
    },
}

_client: Optional[AsyncOpenAI] = None


def provider() -> str:
    name = os.environ.get("LLM_PROVIDER", "").strip().lower()
    if name:
        if name not in _PROVIDERS:
            raise ValueError(f"Unknown LLM_PROVIDER '{name}' (use groq or openai)")
        return name
    if os.environ.get("GROQ_API_KEY"):
        return "groq"
    if os.environ.get("OPENAI_API_KEY"):
        return "openai"
    return "groq"


def api_key() -> str:
    return os.environ.get(_PROVIDERS[provider()]["key_env"], "")


def is_configured() -> bool:
    try:
        return bool(api_key())
    except ValueError:
        return False


def models() -> list[str]:
    override = [m.strip() for m in os.environ.get("LLM_MODEL", "").split(",") if m.strip()]
    return override or list(_PROVIDERS[provider()]["models"])


def _get_client() -> AsyncOpenAI:
    global _client
    if _client is None:
        _client = AsyncOpenAI(api_key=api_key(), base_url=_PROVIDERS[provider()]["base_url"])
    return _client


async def chat(model: str, system: str, user: str, max_tokens: int, temperature: float = 0.1) -> str:
    """Single chat completion. Returns the stripped reply text; raises on API errors."""
    if not api_key():
        name = provider()
        raise RuntimeError(f"{_PROVIDERS[name]['key_env']} is not set (LLM_PROVIDER={name})")
    resp = await _get_client().chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        max_tokens=max_tokens,
        temperature=temperature,
    )
    return (resp.choices[0].message.content or "").strip()

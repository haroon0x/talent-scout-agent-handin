"""Chat-model factory.

Two OpenAI-compatible providers are supported, selected by LLM_PROVIDER:

- ``openrouter``  — https://openrouter.ai/api/v1, key OPENROUTER_API_KEY
- ``opencode_go`` — https://opencode.ai/inference/go/v1, key OPENCODE_API_KEY

Both serve ``meta/muse-ember-1.1:free`` / ``muse-ember-1.1-free``. OpenCode Go
requires a stable ``x-opencode-session`` header per conversation; OpenRouter
accepts optional attribution headers. Switching provider is an env change, not
a code change.
"""

import os
import uuid
from dataclasses import dataclass

from langchain_openai import ChatOpenAI

from talent_scout_agent.config import Settings


@dataclass(frozen=True)
class Provider:
    name: str
    base_url: str
    default_model: str
    key_env: str


PROVIDERS: dict[str, Provider] = {
    "openrouter": Provider(
        name="openrouter",
        base_url="https://openrouter.ai/api/v1",
        default_model="meta/muse-ember-1.1:free",
        key_env="OPENROUTER_API_KEY",
    ),
    "opencode_go": Provider(
        name="opencode_go",
        base_url="https://opencode.ai/inference/go/v1",
        default_model="muse-ember-1.1-free",
        key_env="OPENCODE_API_KEY",
    ),
}


@dataclass(frozen=True)
class ResolvedModel:
    provider: Provider
    api_key: str
    base_url: str
    model: str


def resolve_model(settings: Settings | None = None) -> ResolvedModel:
    """Pick provider, key, base URL and model, or fail with a clear message."""
    settings = settings or Settings.from_env()
    provider = PROVIDERS.get(settings.llm_provider)
    if provider is None:
        known = ", ".join(sorted(PROVIDERS))
        raise ValueError(
            f"Unknown LLM_PROVIDER {settings.llm_provider!r}; expected one of: {known}"
        )

    provider_key = (
        settings.openrouter_api_key
        if provider.name == "openrouter"
        else settings.opencode_api_key
    )
    api_key = settings.llm_api_key or provider_key
    if not api_key:
        raise RuntimeError(
            f"Missing LLM credentials for {provider.name}: set {provider.key_env} "
            "(or LLM_API_KEY) in .env. See .env.example."
        )

    return ResolvedModel(
        provider=provider,
        api_key=api_key,
        base_url=settings.llm_base_url or provider.base_url,
        model=settings.llm_model or provider.default_model,
    )


def get_chat_model(
    settings: Settings | None = None,
    *,
    session_id: str | None = None,
    temperature: float = 0.0,
) -> ChatOpenAI:
    """Build the chat model for the configured provider.

    ``session_id`` keeps OpenCode Go conversations stable; one is generated
    when absent. OpenRouter's attribution headers are set for both.
    """
    resolved = resolve_model(settings)
    headers: dict[str, str] = {
        "HTTP-Referer": "https://github.com/haroon0x/talent-scout-agent",
        "X-Title": "Talent Market Scout Agent",
    }
    if resolved.provider.name == "opencode_go":
        headers["x-opencode-session"] = session_id or f"ses_{uuid.uuid4().hex}"

    options: dict[str, object] = {
        "model": resolved.model,
        "api_key": resolved.api_key,
        "base_url": resolved.base_url,
        "default_headers": headers,
        "temperature": temperature,
        "max_tokens": int(os.getenv("LLM_MAX_TOKENS") or 8192),
        # A stalled free-tier request must fail and retry instead of hanging
        # the whole run; the retry opens a fresh connection.
        "timeout": float(os.getenv("LLM_TIMEOUT") or 120),
        "max_retries": int(os.getenv("LLM_MAX_RETRIES") or 1),
    }
    if resolved.provider.name == "opencode_go":
        # Ember reasons by default until the budget is gone, which is slow and
        # leaves no room for the answer. OpenCode Go exposes the effort knob.
        options["reasoning_effort"] = (
            os.getenv("LLM_REASONING_EFFORT") or "low"
        ).strip().lower()
    return ChatOpenAI(**options)

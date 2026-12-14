"""Environment-backed settings. Secrets never leave .env (see .env.example)."""

import os
from dataclasses import dataclass

from dotenv import load_dotenv


@dataclass(frozen=True)
class Settings:
    # "openrouter" or "opencode_go"; see llm.PROVIDERS.
    llm_provider: str = "openrouter"
    llm_model: str | None = None  # optional override of the provider default
    llm_base_url: str | None = None  # optional override of the provider base URL
    llm_api_key: str | None = None  # optional generic key, used before the provider key
    openrouter_api_key: str | None = None
    opencode_api_key: str | None = None
    adzuna_app_id: str | None = None
    adzuna_app_key: str | None = None
    adzuna_country: str | None = None  # optional override, e.g. "in"
    exa_api_key: str | None = None
    parallel_api_key: str | None = None
    tinyfish_api_key: str | None = None
    jina_api_key: str | None = None
    web_search_provider: str = "auto"  # auto, tinyfish, exa or parallel
    web_reader: str = "auto"  # auto, jina, tinyfish or exa

    @classmethod
    def from_env(cls) -> "Settings":
        load_dotenv()
        return cls(
            llm_provider=(os.getenv("LLM_PROVIDER") or "openrouter").strip().lower(),
            llm_model=os.getenv("LLM_MODEL") or None,
            llm_base_url=os.getenv("LLM_BASE_URL") or None,
            llm_api_key=os.getenv("LLM_API_KEY") or None,
            openrouter_api_key=os.getenv("OPENROUTER_API_KEY") or None,
            opencode_api_key=os.getenv("OPENCODE_API_KEY") or None,
            adzuna_app_id=os.getenv("ADZUNA_APP_ID") or None,
            adzuna_app_key=os.getenv("ADZUNA_API_KEY") or None,
            adzuna_country=os.getenv("ADZUNA_COUNTRY") or None,
            exa_api_key=os.getenv("EXA_API_KEY") or None,
            parallel_api_key=os.getenv("PARALLEL_API_KEY") or None,
            tinyfish_api_key=os.getenv("TINYFISH_API_KEY") or None,
            jina_api_key=os.getenv("JINA_API_KEY") or None,
            web_search_provider=(os.getenv("WEB_SEARCH_PROVIDER") or "auto").strip().lower(),
            web_reader=(os.getenv("WEB_READER") or "auto").strip().lower(),
        )

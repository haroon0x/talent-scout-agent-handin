import pytest

from talent_scout_agent.config import Settings
from talent_scout_agent.llm import PROVIDERS, get_chat_model, resolve_model


def test_openrouter_is_default_and_resolves_its_model():
    settings = Settings(openrouter_api_key="or-key")
    resolved = resolve_model(settings)
    assert resolved.provider.name == "openrouter"
    assert resolved.base_url == "https://openrouter.ai/api/v1"
    assert resolved.model == "meta/muse-ember-1.1:free"
    assert resolved.api_key == "or-key"


def test_opencode_go_resolves_its_model_and_key():
    settings = Settings(llm_provider="opencode_go", opencode_api_key="go-key")
    resolved = resolve_model(settings)
    assert resolved.provider.name == "opencode_go"
    assert resolved.base_url == "https://opencode.ai/inference/go/v1"
    assert resolved.model == "muse-ember-1.1-free"
    assert resolved.api_key == "go-key"


def test_generic_override_wins_over_provider_defaults():
    settings = Settings(
        llm_provider="openrouter",
        openrouter_api_key="or-key",
        llm_api_key="override-key",
        llm_model="meta/muse-ember",
        llm_base_url="https://proxy.example/v1",
    )
    resolved = resolve_model(settings)
    assert resolved.api_key == "override-key"
    assert resolved.model == "meta/muse-ember"
    assert resolved.base_url == "https://proxy.example/v1"


def test_missing_key_names_the_env_variable():
    with pytest.raises(RuntimeError, match="OPENROUTER_API_KEY"):
        resolve_model(Settings())


def test_unknown_provider_lists_the_known_ones():
    with pytest.raises(ValueError, match="openrouter"):
        resolve_model(Settings(llm_provider="nope", openrouter_api_key="k"))


def test_opencode_go_sets_required_session_header():
    model = get_chat_model(
        Settings(llm_provider="opencode_go", opencode_api_key="go-key"),
        session_id="ses_test123",
    )
    headers = model.default_headers
    assert headers["x-opencode-session"] == "ses_test123"


def test_generated_session_header_is_stable_per_model_and_present():
    model = get_chat_model(Settings(opencode_api_key="go-key", llm_provider="opencode_go"))
    session = model.default_headers["x-opencode-session"]
    assert session.startswith("ses_") and len(session) > 10


def test_openrouter_sets_attribution_without_session_header():
    model = get_chat_model(Settings(openrouter_api_key="or-key"))
    assert "x-opencode-session" not in model.default_headers
    assert model.default_headers["X-Title"] == "Talent Market Scout Agent"


def test_provider_catalog_matches_the_documented_model_ids():
    assert PROVIDERS["openrouter"].default_model == "meta/muse-ember-1.1:free"
    assert PROVIDERS["opencode_go"].default_model == "muse-ember-1.1-free"


def test_calls_have_a_finite_timeout_and_one_retry(monkeypatch):
    monkeypatch.delenv("LLM_TIMEOUT", raising=False)
    monkeypatch.delenv("LLM_MAX_RETRIES", raising=False)
    model = get_chat_model(Settings(openrouter_api_key="k"))
    assert model.request_timeout == 120.0
    assert model.max_retries == 1


def test_timeout_and_retries_can_be_configured(monkeypatch):
    monkeypatch.setenv("LLM_TIMEOUT", "45")
    monkeypatch.setenv("LLM_MAX_RETRIES", "0")
    model = get_chat_model(Settings(openrouter_api_key="k"))
    assert model.request_timeout == 45.0
    assert model.max_retries == 0


def test_opencode_go_uses_low_reasoning_effort_by_default(monkeypatch):
    monkeypatch.delenv("LLM_REASONING_EFFORT", raising=False)
    model = get_chat_model(
        Settings(llm_provider="opencode_go", opencode_api_key="go-key")
    )
    assert model.reasoning_effort == "low"


def test_reasoning_effort_can_be_configured_and_is_skipped_for_openrouter(
    monkeypatch,
):
    monkeypatch.setenv("LLM_REASONING_EFFORT", "minimal")
    go = get_chat_model(
        Settings(llm_provider="opencode_go", opencode_api_key="go-key")
    )
    assert go.reasoning_effort == "minimal"

    monkeypatch.delenv("LLM_REASONING_EFFORT")
    openrouter = get_chat_model(Settings(openrouter_api_key="or-key"))
    assert openrouter.reasoning_effort is None

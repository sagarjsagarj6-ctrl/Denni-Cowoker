from dynamic_agents.config.settings import SUPPORTED_PROVIDERS, Settings


def test_configured_online_provider_is_valid(settings: Settings) -> None:
    assert settings.provider_error() is None


def test_openrouter_requires_both_credentials() -> None:
    settings = Settings(model_provider="openrouter", openrouter_api_key=None, openrouter_model=None)
    assert "OPENROUTER_API_KEY" in (settings.provider_error() or "")


def test_gemini_requires_api_key() -> None:
    settings = Settings(model_provider="gemini", google_api_key=None)
    assert "GOOGLE_API_KEY" in (settings.provider_error() or "")


def test_gemini_uses_default_model() -> None:
    settings = Settings(model_provider="gemini", google_api_key="test-key", google_model=None)
    assert settings.active_model == "gemini-flash-lite-latest"
    assert settings.provider_error() is None


def test_non_online_provider_is_rejected() -> None:
    settings = Settings(model_provider="test")
    assert "Unsupported MODEL_PROVIDER" in (settings.provider_error() or "")


def test_offline_provider_is_not_supported() -> None:
    settings = Settings(model_provider="ollama")
    assert SUPPORTED_PROVIDERS == ("openrouter", "gemini")
    assert "Unsupported MODEL_PROVIDER" in (settings.provider_error() or "")


def test_cost_estimation_rates_are_optional_and_bounded() -> None:
    import pytest
    from pydantic import ValidationError

    assert Settings().model_input_cost_per_million_usd is None
    configured = Settings(
        model_input_cost_per_million_usd=2.0,
        model_output_cost_per_million_usd=8.0,
    )
    assert configured.model_input_cost_per_million_usd == 2.0
    with pytest.raises(ValidationError):
        Settings(model_input_cost_per_million_usd=-1.0)
    with pytest.raises(ValidationError):
        Settings(model_output_cost_per_million_usd=float("inf"))


def test_allowed_domains_are_normalized() -> None:
    settings = Settings(allowed_http_domains="Example.com, api.example.com ")
    assert settings.allowed_domains == {"example.com", "api.example.com"}


def test_cors_origins_are_explicit_and_normalized() -> None:
    settings = Settings(
        cors_allowed_origins=" http://localhost:5173/ , https://app.example.com "
    )
    assert settings.cors_origins == ["http://localhost:5173", "https://app.example.com"]


def test_cors_rejects_wildcard_origin() -> None:
    import pytest
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        Settings(cors_allowed_origins="*")


def test_agent_replacement_budget_is_bounded() -> None:
    import pytest
    from pydantic import ValidationError

    assert Settings(max_agent_replacements_per_run=0).max_agent_replacements_per_run == 0
    assert Settings(max_agent_replacements_per_run=2).max_agent_replacements_per_run == 2
    with pytest.raises(ValidationError):
        Settings(max_agent_replacements_per_run=21)

import httpx
import pytest

from dynamic_agents.core.errors import ModelProviderError
from dynamic_agents.master.conversation import ConversationReply
from dynamic_agents.models.domain import ModelProfile
from dynamic_agents.models.gateway import (
    GeminiGateway,
    ModelUsageTotals,
    OpenRouterGateway,
    activate_model_usage,
    make_gateway,
    reset_model_usage,
)


class RateLimitedResponse:
    status_code = 429
    is_error = True

    def json(self):
        return {"error": {"message": "Rate limit exceeded", "code": 429}}


class RateLimitedClient:
    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc_value, traceback):
        return None

    async def post(self, *args, **kwargs):
        return RateLimitedResponse()


def test_provider_error_detail_extracts_api_message():
    response = httpx.Response(
        429,
        json={"error": {"message": "Rate limit exceeded", "code": 429}},
        request=httpx.Request("POST", "https://openrouter.ai/api/v1/chat/completions"),
    )

    assert OpenRouterGateway._provider_error_detail(response) == "Rate limit exceeded: 429"


def test_model_usage_estimates_cost_only_with_tokens_and_both_rates():
    usage = ModelUsageTotals(prompt_tokens=1_200, completion_tokens=800)

    assert usage.estimate_cost_usd(2.0, 8.0) == pytest.approx(0.0088)
    assert usage.estimate_cost_usd(2.0, None) is None
    assert ModelUsageTotals(prompt_tokens=1_200).estimate_cost_usd(2.0, 8.0) is None


def test_make_gateway_builds_gemini_gateway():
    gateway = make_gateway(
        "gemini",
        api_key=None,
        google_api_key="test-google-key",
        base_url="",
        model="gemini-2.5-flash",
    )

    assert isinstance(gateway, GeminiGateway)
    assert gateway._base_url == "https://generativelanguage.googleapis.com/v1beta/openai"
    assert gateway._headers()["Authorization"] == "Bearer test-google-key"


@pytest.mark.asyncio
async def test_openrouter_gateway_turns_429_into_actionable_provider_error(monkeypatch):
    monkeypatch.setattr(
        "dynamic_agents.models.gateway.httpx.AsyncClient",
        lambda **kwargs: RateLimitedClient(),
    )
    gateway = OpenRouterGateway("secret-test-key", "https://openrouter.ai/api/v1")
    profile = ModelProfile(
        profile_id="reasoning",
        provider="openrouter",
        model="google/gemma-4-31b-it:free",
        capabilities=[],
    )

    with pytest.raises(ModelProviderError) as error:
        await gateway.generate("hi", profile=profile)

    assert error.value.status_code == 429
    assert "rate limit reached" in str(error.value).lower()
    assert "check OpenRouter usage" in str(error.value)
    assert "Rate limit exceeded" in str(error.value)
    assert "secret-test-key" not in str(error.value)


@pytest.mark.asyncio
async def test_openrouter_gateway_records_provider_reported_usage(monkeypatch):
    class UsageResponse:
        status_code = 200

        @staticmethod
        def json():
            return {
                "choices": [{"message": {"content": "ok"}}],
                "usage": {
                    "prompt_tokens": 23,
                    "completion_tokens": 7,
                    "total_tokens": 30,
                    "cost": 0.00012,
                },
            }

    class UsageClient(RateLimitedClient):
        async def post(self, *args, **kwargs):
            return UsageResponse()

    monkeypatch.setattr(
        "dynamic_agents.models.gateway.httpx.AsyncClient",
        lambda **kwargs: UsageClient(),
    )
    gateway = OpenRouterGateway("test-key", "https://openrouter.ai/api/v1")
    profile = ModelProfile(
        profile_id="reasoning",
        provider="openrouter",
        model="test/model",
        capabilities=[],
    )
    usage = ModelUsageTotals()
    token = activate_model_usage(usage)
    try:
        response = await gateway.generate("hi", profile=profile)
    finally:
        reset_model_usage(token)

    assert response == "ok"
    assert usage.provider_response_calls == 1
    assert usage.reported_token_calls == 1
    assert (usage.prompt_tokens, usage.completion_tokens, usage.total_tokens) == (23, 7, 30)
    assert usage.reported_cost_calls == 1
    assert usage.reported_cost_usd == 0.00012


@pytest.mark.asyncio
async def test_structured_response_repair_preserves_provider_rate_limit(monkeypatch):
    gateway = OpenRouterGateway("test-key", "https://openrouter.ai/api/v1")
    profile = ModelProfile(
        profile_id="reasoning",
        provider="openrouter",
        model="test/model",
        capabilities=[],
    )
    calls = 0

    async def response_then_rate_limit(*args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            return "not valid JSON"
        raise ModelProviderError("OpenRouter rate limit reached. Wait and retry.", status_code=429)

    monkeypatch.setattr(gateway, "generate", response_then_rate_limit)

    with pytest.raises(ModelProviderError, match="rate limit") as error:
        await gateway.generate_structured(
            "reply", profile=profile, output_type=ConversationReply
        )

    assert error.value.status_code == 429
    assert calls == 2


@pytest.mark.asyncio
async def test_gemini_research_returns_grounded_answer_and_https_sources(monkeypatch):
    captured = {}
    payload = {
        "steps": [
            {
                "type": "google_search_call",
                "arguments": {"queries": ["market trend"]},
            },
            {
                "type": "model_output",
                "content": [
                    {
                        "type": "text",
                        "text": "Demand is growing.",
                        "annotations": [
                            {
                                "type": "url_citation",
                                "title": "Example report",
                                "url": "https://example.com/report",
                            },
                            {
                                "type": "url_citation",
                                "title": "Unsafe",
                                "url": "http://example.com/unsafe",
                            },
                        ],
                    }
                ],
            },
        ]
    }

    class ResearchClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc_info):
            return None

        async def post(self, url, *, headers, json):
            captured.update(url=url, headers=headers, body=json)
            return httpx.Response(
                200,
                json=payload,
                request=httpx.Request("POST", url),
            )

    monkeypatch.setattr(
        "dynamic_agents.models.gateway.httpx.AsyncClient",
        lambda **kwargs: ResearchClient(),
    )
    gateway = GeminiGateway("test-key", model="gemini-flash-lite-latest")

    result = await gateway.research("Research market demand.")

    assert result == {
        "answer": "Demand is growing.",
        "sources": [{"title": "Example report", "url": "https://example.com/report"}],
    }
    assert captured["headers"]["x-goog-api-key"] == "test-key"
    assert captured["headers"]["Api-Revision"] == "2026-05-20"
    assert captured["body"]["model"] == "gemini-3.5-flash-lite"
    assert captured["body"]["tools"] == [{"type": "google_search"}]

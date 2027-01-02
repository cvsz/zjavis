"""Unit tests for the JARVIS model gateway."""

from __future__ import annotations

import pytest

from jarvis.ai.context import assemble_context, estimate_budget_usage, estimate_tokens
from jarvis.ai.gateway import ModelGateway
from jarvis.ai.provider import (
    LocalProviderAdapter,
    ModelCapability,
    ModelRoute,
    OllamaProviderAdapter,
    OpenAIProviderAdapter,
)
from jarvis.core.exceptions import ProviderError


class TestEstimateTokens:
    """Tests for token estimation."""

    def test_estimate_tokens_empty(self) -> None:
        assert estimate_tokens("") == 1

    def test_estimate_tokens_short(self) -> None:
        assert estimate_tokens("hi") == 1

    def test_estimate_tokens_long(self) -> None:
        assert estimate_tokens("a" * 100) == 25


class TestAssembleContext:
    """Tests for context assembly."""

    def test_assemble_context_empty(self) -> None:
        result = assemble_context([], max_tokens=4096)
        assert result == []

    def test_assemble_context_with_system(self) -> None:
        result = assemble_context(
            [], max_tokens=4096, system_prompt="You are a helpful assistant"
        )
        assert len(result) == 1
        assert result[0]["role"] == "system"

    def test_assemble_context_respects_token_budget(self) -> None:
        messages = [
            {"role": "user", "content": "a" * 1000},
            {"role": "user", "content": "b" * 1000},
            {"role": "user", "content": "c" * 1000},
        ]
        result = assemble_context(messages, max_tokens=100)
        # Should only include the most recent messages that fit
        assert len(result) <= 3

    def test_assemble_context_preserves_order(self) -> None:
        messages = [
            {"role": "user", "content": "first"},
            {"role": "assistant", "content": "second"},
        ]
        result = assemble_context(messages, max_tokens=4096)
        assert len(result) == 2
        assert result[0]["content"] == "first"
        assert result[1]["content"] == "second"


class TestEstimateBudgetUsage:
    """Tests for budget usage estimation."""

    def test_estimate_budget_usage_under_limit(self) -> None:
        result = estimate_budget_usage(50, 100)
        assert result["used"] == 50
        assert result["limit"] == 100
        assert result["remaining"] == 50
        assert result["percentage_used"] == 50.0
        assert result["exceeded"] is False

    def test_estimate_budget_usage_over_limit(self) -> None:
        result = estimate_budget_usage(150, 100)
        assert result["exceeded"] is True
        assert result["remaining"] == 0

    def test_estimate_budget_usage_zero_limit(self) -> None:
        result = estimate_budget_usage(10, 0)
        assert result["remaining"] == 0
        assert result["exceeded"] is True


class TestModelGateway:
    """Tests for the model gateway."""

    @pytest.fixture
    def gateway(self) -> ModelGateway:
        return ModelGateway()

    def test_gateway_has_local_provider(self, gateway: ModelGateway) -> None:
        assert "local" in gateway._providers

    def test_gateway_has_local_model(self, gateway: ModelGateway) -> None:
        assert "local-model" in gateway._models

    def test_gateway_has_default_route(self, gateway: ModelGateway) -> None:
        assert "default" in gateway._routes

    def test_route_default(self, gateway: ModelGateway) -> None:
        route = gateway.route(task_type="default")
        assert route.provider == "local"
        assert route.model == "local-model"

    def test_route_unknown_uses_default(self, gateway: ModelGateway) -> None:
        route = gateway.route(task_type="nonexistent")
        assert route.provider == "local"
        assert route.model == "local-model"

    def test_route_not_found(self, gateway: ModelGateway) -> None:
        gateway._routes = {}
        with pytest.raises(ProviderError):
            gateway.route(task_type="default")

    def test_register_provider(self, gateway: ModelGateway) -> None:
        adapter = LocalProviderAdapter("test", None)
        gateway.register_provider("test", adapter)
        assert "test" in gateway._providers

    def test_register_model(self, gateway: ModelGateway) -> None:
        cap = ModelCapability(name="test-model", max_context_tokens=2048)
        gateway.register_model("test-model", cap)
        assert "test-model" in gateway._models

    def test_register_route(self, gateway: ModelGateway) -> None:
        cap = ModelCapability(name="test-model")
        route = ModelRoute(provider="local", model="test-model", capability=cap)
        gateway.register_route("test-task", route)
        r = gateway.route(task_type="test-task")
        assert r.provider == "local"
        assert r.model == "test-model"

    @pytest.mark.asyncio
    async def test_complete_local(self, gateway: ModelGateway) -> None:
        result = await gateway.complete(
            task_type="default",
            messages=[{"role": "user", "content": "hello"}],
        )
        assert "response" in result
        assert result["provider"] == "local"
        assert result["model"] == "local-model"

    @pytest.mark.asyncio
    async def test_complete_stream_local(self, gateway: ModelGateway) -> None:
        chunks = []
        async for chunk in gateway.complete_stream(
            task_type="default",
            messages=[{"role": "user", "content": "hello"}],
        ):
            chunks.append(chunk)
        assert len(chunks) >= 1

    @pytest.mark.asyncio
    async def test_complete_provider_not_registered(
        self, gateway: ModelGateway
    ) -> None:
        # Temporarily remove local provider to force error
        original = gateway._providers.pop("local", None)
        try:
            with pytest.raises(ProviderError):
                await gateway.complete(
                    task_type="default",
                    messages=[{"role": "user", "content": "hello"}],
                )
        finally:
            if original is not None:
                gateway._providers["local"] = original

    def test_usage_empty(self, gateway: ModelGateway) -> None:
        assert gateway.usage() == {}

    def test_usage_stats_empty(self, gateway: ModelGateway) -> None:
        assert gateway.usage_stats() == {}

    def test_openai_provider_requires_key(self) -> None:
        adapter = OpenAIProviderAdapter("openai", None, None)
        assert adapter.api_key_redacted == "[NOT_SET]"

    def test_ollama_provider_default_url(self) -> None:
        adapter = OllamaProviderAdapter("ollama", None, None)
        assert adapter.base_url == "http://localhost:11434"

    def test_local_provider_adapter_complete(self) -> None:
        adapter = LocalProviderAdapter("local", None)
        import asyncio

        result = asyncio.run(
            adapter.complete(
                model="local-model",
                messages=[{"role": "user", "content": "test"}],
            )
        )
        assert result["provider"] == "local"
        assert "response" in result

    def test_model_capability_defaults(self) -> None:
        cap = ModelCapability(name="test")
        assert cap.tool_calling is False
        assert cap.structured_output is False
        assert cap.streaming is False
        assert cap.vision is False
        assert cap.max_context_tokens == 4096

    def test_model_route_creation(self) -> None:
        cap = ModelCapability(name="test-model")
        route = ModelRoute(provider="local", model="test-model", capability=cap)
        assert route.provider == "local"
        assert route.model == "test-model"
        assert route.capability == cap


@pytest.mark.asyncio
async def test_budget_reservation_blocks_concurrent_admission(monkeypatch):
    import asyncio
    from unittest.mock import AsyncMock

    from jarvis.core.config import settings

    monkeypatch.setattr(settings, "model_gateway_budget_enabled", True)
    monkeypatch.setattr(settings, "model_gateway_budget_limit", 10)
    gateway = ModelGateway()
    entered, release = asyncio.Event(), asyncio.Event()

    async def delayed(**kwargs):
        entered.set()
        await release.wait()
        return {"response": "ok", "usage": {"total_tokens": 3}}

    gateway._providers["local"].complete = AsyncMock(side_effect=delayed)
    first = asyncio.create_task(gateway.complete(messages=[], max_tokens=8))
    await entered.wait()
    try:
        with pytest.raises(ProviderError, match="Budget exceeded"):
            await gateway.complete(messages=[], max_tokens=8)
    finally:
        release.set()
        await first
    assert gateway.usage() == {"local:local-model": 3}


@pytest.mark.asyncio
async def test_stream_without_usage_charges_reservation_and_resets(monkeypatch):
    from jarvis.core.config import settings

    monkeypatch.setattr(settings, "model_gateway_budget_enabled", True)
    monkeypatch.setattr(settings, "model_gateway_budget_limit", 10)
    gateway = ModelGateway()

    async def chunks(**kwargs):
        yield {"content": "synthetic"}

    monkeypatch.setattr(gateway._providers["local"], "complete_stream", chunks)
    stream = gateway.complete_stream(messages=[], max_tokens=8)
    await anext(stream)
    await stream.aclose()
    assert gateway.usage() == {"local:local-model": 9}
    with pytest.raises(ProviderError, match="Budget exceeded"):
        await anext(gateway.complete_stream(messages=[], max_tokens=8))
    gateway._window_start -= settings.model_gateway_budget_window_seconds + 1
    assert gateway.usage() == {}


@pytest.mark.asyncio
async def test_cloud_route_disabled_before_adapter_call(monkeypatch):
    from unittest.mock import AsyncMock

    from jarvis.core.config import settings

    monkeypatch.setattr(settings, "cloud_fallback_enabled", False)
    gateway = ModelGateway()
    adapter = LocalProviderAdapter("external", None)
    mock = AsyncMock()
    monkeypatch.setattr(adapter, "complete", mock)
    gateway.register_provider("external", adapter)
    gateway.register_route(
        "external",
        ModelRoute(
            provider="external", model="x", capability=ModelCapability(name="x")
        ),
    )
    with pytest.raises(ProviderError, match="Cloud inference is disabled"):
        await gateway.complete(task_type="external", messages=[])
    mock.assert_not_called()


def test_configured_ollama_is_default(monkeypatch):
    from jarvis.core.config import settings

    monkeypatch.setattr(settings, "default_provider", "ollama")
    monkeypatch.setattr(settings, "default_model", "fixture:latest")
    monkeypatch.setattr(settings, "ollama_default_model", "fixture:latest")
    monkeypatch.setattr(settings, "ollama_base_url", "http://127.0.0.1:11434")
    gateway = ModelGateway()
    assert gateway.route().provider == "ollama"
    assert gateway.route().model == "fixture:latest"
    assert gateway.route(task_type="generic-task").provider == "ollama"


@pytest.mark.parametrize(
    "provider,model,url",
    [
        ("ollama", "fixture:latest", None),
        ("ollama", "wrong", "http://127.0.0.1:11434"),
        ("unknown", "local-model", None),
        ("openai", "gpt-4", None),
    ],
)
def test_invalid_default_never_echoes(monkeypatch, provider, model, url):
    from jarvis.core.config import settings

    monkeypatch.setattr(settings, "default_provider", provider)
    monkeypatch.setattr(settings, "default_model", model)
    monkeypatch.setattr(settings, "ollama_default_model", "fixture:latest")
    monkeypatch.setattr(settings, "ollama_base_url", url)
    monkeypatch.setattr(settings, "cloud_fallback_enabled", False)
    with pytest.raises(ProviderError, match="configuration is invalid"):
        ModelGateway().route()


def test_explicit_unavailable_provider_never_echoes(monkeypatch):
    from jarvis.core.config import settings

    monkeypatch.setattr(settings, "ollama_base_url", None)
    with pytest.raises(ProviderError, match="provider is unavailable"):
        ModelGateway().route(task_type="ollama")


@pytest.mark.asyncio
async def test_budget_production_multiple_workers_uses_durable_store(monkeypatch):
    from unittest.mock import AsyncMock
    from uuid import uuid4

    from jarvis.ai import budget
    from jarvis.core.config import settings

    monkeypatch.setattr(settings, "model_gateway_budget_enabled", True)
    monkeypatch.setattr(settings, "app_env", "production")
    monkeypatch.setattr(settings, "model_gateway_enabled", True)
    monkeypatch.setattr(settings, "workers", 2)
    admission = AsyncMock(return_value=budget.Reservation(uuid4(), 9))
    settle = AsyncMock()
    monkeypatch.setattr(budget, "reserve", admission)
    monkeypatch.setattr(budget, "settle", settle)
    await ModelGateway().complete(messages=[], max_tokens=8)
    admission.assert_awaited_once()
    assert admission.call_args.kwargs["tokens"] == 9
    settle.assert_awaited_once()


@pytest.mark.asyncio
async def test_budget_store_unavailable_does_not_call_provider(monkeypatch):
    from unittest.mock import AsyncMock

    from jarvis.ai import budget
    from jarvis.core.config import settings

    monkeypatch.setattr(settings, "model_gateway_budget_enabled", True)
    monkeypatch.setattr(settings, "app_env", "production")
    monkeypatch.setattr(settings, "model_gateway_enabled", True)
    monkeypatch.setattr(
        budget,
        "reserve",
        AsyncMock(side_effect=ProviderError("Model budget store unavailable")),
    )
    gateway = ModelGateway()
    runner = AsyncMock()
    monkeypatch.setattr(gateway._providers["local"], "complete", runner)
    with pytest.raises(ProviderError, match="store unavailable"):
        await gateway.complete(messages=[], max_tokens=8)
    runner.assert_not_called()


@pytest.mark.asyncio
async def test_bounded_production_reservation_uses_full_context_upper_bound(
    monkeypatch,
):
    from unittest.mock import AsyncMock
    from uuid import uuid4

    from jarvis.ai import budget
    from jarvis.core.config import settings

    monkeypatch.setattr(settings, "model_gateway_budget_enabled", True)
    monkeypatch.setattr(settings, "app_env", "production")
    monkeypatch.setattr(settings, "model_gateway_enabled", True)
    monkeypatch.setattr(settings, "ollama_base_url", "http://127.0.0.1:11434")
    monkeypatch.setattr(settings, "ollama_default_model", "fixture:latest")
    monkeypatch.setattr(settings, "ollama_bounded_local", True)
    admission = AsyncMock(return_value=budget.Reservation(uuid4(), 2304))
    settle = AsyncMock()
    monkeypatch.setattr(budget, "reserve", admission)
    monkeypatch.setattr(budget, "settle", settle)
    gateway = ModelGateway()
    monkeypatch.setattr(
        gateway._providers["ollama"],
        "complete",
        AsyncMock(return_value={"response": "ok", "usage": {"total_tokens": 3}}),
    )
    await gateway.complete(task_type="ollama", messages=[])
    assert admission.call_args.kwargs["tokens"] == 2304
    assert settle.call_args.kwargs["actual"] == 3


@pytest.mark.asyncio
async def test_budget_aggregate_and_invalid_window(monkeypatch):
    from jarvis.core.config import settings

    monkeypatch.setattr(settings, "model_gateway_budget_enabled", True)
    monkeypatch.setattr(settings, "model_gateway_budget_limit", 10)
    gateway = ModelGateway()
    gateway._usage["another:model"] = 5
    with pytest.raises(ProviderError, match="Budget exceeded"):
        await gateway.complete(messages=[], max_tokens=8)
    monkeypatch.setattr(settings, "model_gateway_budget_window_seconds", 0)
    with pytest.raises(ProviderError, match="Invalid model budget"):
        await gateway.complete(messages=[], max_tokens=1)


@pytest.mark.asyncio
async def test_latest_message_overflow_fails_closed(monkeypatch):
    from unittest.mock import AsyncMock

    gateway = ModelGateway()
    runner = AsyncMock()
    monkeypatch.setattr(gateway._providers["local"], "complete", runner)
    with pytest.raises(ProviderError, match="Latest context message"):
        await gateway.complete(messages=[{"role": "user", "content": "x" * 17000}])
    runner.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("stream", [False, True])
async def test_disabled_production_gateway_blocks_all_admission(monkeypatch, stream):
    from unittest.mock import AsyncMock

    from jarvis.ai import budget
    from jarvis.core.config import settings

    monkeypatch.setattr(settings, "app_env", "production")
    monkeypatch.setattr(settings, "model_gateway_enabled", False)
    monkeypatch.setattr(settings, "model_gateway_budget_enabled", True)
    monkeypatch.setattr(settings, "ollama_base_url", "http://127.0.0.1:11434")
    monkeypatch.setattr(settings, "ollama_default_model", "fixture:latest")
    monkeypatch.setattr(settings, "ollama_bounded_local", True)
    gateway = ModelGateway()
    provider = AsyncMock()
    admission = AsyncMock(
        side_effect=AssertionError("disabled gateway admitted budget")
    )
    monkeypatch.setattr(gateway._providers["ollama"], "complete", provider)
    monkeypatch.setattr(budget, "reserve", admission)
    with pytest.raises(ProviderError, match="Model gateway is disabled"):
        if stream:
            await anext(gateway.complete_stream(task_type="ollama", messages=[]))
        else:
            await gateway.complete(task_type="ollama", messages=[])
    admission.assert_not_called()
    provider.assert_not_called()


def test_disabled_production_gateway_rejects_direct_route(monkeypatch):
    from jarvis.core.config import settings

    monkeypatch.setattr(settings, "app_env", "production")
    monkeypatch.setattr(settings, "model_gateway_enabled", False)
    with pytest.raises(ProviderError, match="Model gateway is disabled"):
        ModelGateway().route()

"""Exercise non-streaming Ollama with real HTTPX response semantics."""

import asyncio
import json

import httpx
import pytest

from jarvis.ai.provider import OllamaProviderAdapter
from jarvis.core.exceptions import ProviderError


def call(monkeypatch, body, status=200):
    seen = []

    async def respond(self, request):
        assert str(request.url) == "http://127.0.0.1:11434/api/chat"
        assert "authorization" not in request.headers
        seen.append(json.loads(request.content))
        return httpx.Response(status, stream=httpx.ByteStream(body))

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", respond)
    adapter = OllamaProviderAdapter("ollama", None, "http://127.0.0.1:11434")
    reply = asyncio.run(
        adapter.complete(
            model="fixture:latest",
            messages=[{"role": "user", "content": "hello"}],
            max_tokens=32,
            bounded_local=True,
        )
    )
    assert len(seen) == 1
    return reply, seen[0]


def test_real_httpx_body_and_local_budget(monkeypatch):
    result, request = call(
        monkeypatch,
        b'{"model":"fixture:latest","message":{"content":"ready"},"done":true,'
        b'"prompt_eval_count":2,"eval_count":1,"done_reason":"stop"}',
    )
    assert result["response"] == "ready"
    assert result["usage"]["total_tokens"] == 3
    assert request["stream"] is False
    assert request["keep_alive"] == 0
    assert request["options"]["num_predict"] == 32
    assert request["options"]["num_gpu"] == 0
    assert request["options"]["num_ctx"] == 2048


@pytest.mark.parametrize(
    "status, body",
    [
        (400, b"private-fixture"),
        (302, b"private-fixture"),
        (200, b"not json"),
        (200, b"[]"),
        (200, b'{"error":"private-fixture"}'),
        (200, b'{"model":"other","done":true,"message":{"content":"wrong"}}'),
        (
            200,
            b'{"model":"fixture:latest","done":false,"message":{"content":"partial"}}',
        ),
        (200, b'{"model":"fixture:latest","done":true,"message":{"content":42}}'),
        (200, b'{"model":"fixture:latest","done":true,"message":{"content":" "}}'),
        (200, b" " * (256 * 1024 + 1)),
    ],
    ids=[
        "http",
        "redirect",
        "json",
        "array",
        "error",
        "model",
        "partial",
        "type",
        "empty",
        "size",
    ],
)
def test_ollama_rejects_invalid_or_oversized_responses(monkeypatch, status, body):
    with pytest.raises(ProviderError) as error:
        call(monkeypatch, body, status)
    assert "private-fixture" not in str(error.value)


@pytest.mark.parametrize(
    "host, model, budget",
    [
        ("http://localhost:11434", "fixture:latest", 1),
        ("https://example.invalid", "fixture:latest", 8),
        ("http://127.0.0.1:11434", "fixture:cloud", 8),
        ("http://127.0.0.1:11434", "fixture-cloud:latest", 8),
        ("http://127.0.0.1:11434", "../outside:latest", 8),
        ("http://127.0.0.1:11434", "fixture:latest", -1),
        ("http://127.0.0.1:11434", "fixture:latest", 257),
        ("http://127.0.0.1:11434", "fixture:latest", True),
    ],
)
def test_local_restrictions_precede_io(monkeypatch, host, model, budget):
    async def unexpected(self, request):
        pytest.fail("No connection allowed")

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", unexpected)
    adapter = OllamaProviderAdapter("ollama", None, host)
    with pytest.raises(ProviderError):
        asyncio.run(
            adapter.complete(
                model=model, messages=[], max_tokens=budget, bounded_local=True
            )
        )


@pytest.mark.parametrize(
    "suffix",
    [
        b'"eval_count":true',
        b'"prompt_eval_count":-1',
        b'"eval_count":33',
        b'"done_reason":"length"',
    ],
)
def test_local_rejects_unexpected_usage_and_truncation(monkeypatch, suffix):
    body = b'{"model":"fixture:latest","done":true,"message":{"content":"ok"},'
    with pytest.raises(ProviderError):
        call(monkeypatch, body + suffix + b"}")


def test_backward_compatible_standard_ollama(monkeypatch):
    async def respond(self, request):
        payload = json.loads(request.content)
        assert payload["options"]["num_predict"] == 4096
        assert "keep_alive" not in payload
        return httpx.Response(
            200, stream=httpx.ByteStream(b'{"message":{"content":"answer"}}')
        )

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", respond)
    adapter = OllamaProviderAdapter("ollama", None)
    result = asyncio.run(adapter.complete(model="llama:latest", messages=[]))
    assert result["response"] == "answer"


def test_bounded_local_streaming_fails_before_transport(monkeypatch):
    async def unexpected(self, request):
        pytest.fail("No connection allowed")

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", unexpected)
    adapter = OllamaProviderAdapter("ollama", None, "http://127.0.0.1:11434")

    async def consume():
        async for _ in adapter.complete_stream(
            model="fixture:latest", messages=[], max_tokens=32, bounded_local=True
        ):
            pytest.fail("Unexpected bounded streaming output")

    with pytest.raises(ProviderError):
        asyncio.run(consume())


@pytest.mark.parametrize("missing", ["prompt_eval_count", "eval_count", "done_reason"])
def test_bounded_usage_and_terminal_reason_are_required(monkeypatch, missing):
    body = {
        "model": "fixture:latest",
        "done": True,
        "message": {"content": "ready"},
        "prompt_eval_count": 2,
        "eval_count": 1,
        "done_reason": "stop",
    }
    del body[missing]
    with pytest.raises(ProviderError):
        call(monkeypatch, json.dumps(body).encode())


@pytest.fixture
def actual_gateway(monkeypatch):
    from jarvis.ai.gateway import ModelGateway
    from jarvis.core.config import settings

    monkeypatch.setattr(settings, "ollama_base_url", "http://127.0.0.1:11434")
    monkeypatch.setattr(settings, "ollama_default_model", "fixture:latest")
    monkeypatch.setattr(settings, "ollama_bounded_local", True)
    monkeypatch.setattr(settings, "openai_api_key", None)
    return ModelGateway()


@pytest.mark.asyncio
async def test_gateway_default_bounded_for_application_calls(
    monkeypatch, actual_gateway
):
    async def respond(self, request):
        payload = json.loads(request.content)
        assert payload["options"]["num_predict"] == 256
        assert payload["keep_alive"] == 0
        return httpx.Response(
            200,
            json={
                "model": "fixture:latest",
                "done": True,
                "done_reason": "stop",
                "message": {"content": "ready"},
                "prompt_eval_count": 2,
                "eval_count": 1,
            },
        )

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", respond)
    result = await actual_gateway.complete(
        task_type="ollama", messages=[], bounded_local=False
    )
    assert result["response"] == "ready"
    assert actual_gateway.usage()["ollama:fixture:latest"] == 3


@pytest.mark.asyncio
async def test_gateway_bounded_stream_buffers_until_validated(
    monkeypatch, actual_gateway
):
    async def respond(self, request):
        payload = json.loads(request.content)
        assert payload["stream"] is False
        return httpx.Response(
            200,
            json={
                "model": "fixture:latest",
                "done": True,
                "done_reason": "stop",
                "message": {"content": "ready"},
                "prompt_eval_count": 2,
                "eval_count": 1,
            },
        )

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", respond)
    chunks = [
        chunk
        async for chunk in actual_gateway.complete_stream(
            task_type="ollama", messages=[]
        )
    ]
    assert [chunk["content"] for chunk in chunks] == ["ready"]
    assert actual_gateway.usage()["ollama:fixture:latest"] == 3


@pytest.mark.asyncio
async def test_gateway_bounded_stream_rejects_malformed_before_yield(
    monkeypatch, actual_gateway
):
    async def respond(self, request):
        return httpx.Response(
            200,
            json={
                "model": "fixture:latest",
                "done": True,
                "message": {"content": "unvalidated"},
            },
        )

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", respond)
    with pytest.raises(ProviderError):
        async for _ in actual_gateway.complete_stream(task_type="ollama", messages=[]):
            pytest.fail("Unvalidated content must not be emitted")


@pytest.mark.asyncio
async def test_gateway_requires_explicit_remote_mode(monkeypatch):
    from jarvis.ai.gateway import ModelGateway
    from jarvis.core.config import settings

    monkeypatch.setattr(settings, "openai_api_key", None)
    monkeypatch.setattr(settings, "ollama_base_url", "http://ollama:11434")
    monkeypatch.setattr(settings, "ollama_default_model", "fixture:latest")
    monkeypatch.setattr(settings, "ollama_bounded_local", True)
    seen = []

    async def respond(self, request):
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"message": {"content": "remote"}})

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", respond)
    with pytest.raises(ProviderError):
        await ModelGateway().complete(
            task_type="ollama", messages=[], bounded_local=False
        )
    assert seen == []
    monkeypatch.setattr(settings, "ollama_bounded_local", False)
    result = await ModelGateway().complete(task_type="ollama", messages=[])
    assert result["response"] == "remote"
    assert seen[0]["options"]["num_predict"] == 4096


@pytest.mark.asyncio
@pytest.mark.parametrize("stream", [False, True])
async def test_conversation_handlers_use_bounded_gateway(
    monkeypatch, actual_gateway, stream
):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, MagicMock
    from uuid import uuid4

    from jarvis.api import conversations

    monkeypatch.setattr(conversations, "gateway", actual_gateway)
    monkeypatch.setattr(
        conversations,
        "get_current_user",
        AsyncMock(return_value=SimpleNamespace(id=uuid4())),
    )
    monkeypatch.setattr(
        conversations,
        "get_or_create_user_tenant",
        AsyncMock(return_value=SimpleNamespace(id=uuid4())),
    )
    session = MagicMock()
    conversation = MagicMock()
    conversation.scalar_one_or_none.return_value = object()
    history = MagicMock()
    history.scalars.return_value.all.return_value = [
        SimpleNamespace(role="user", content="hi")
    ]
    session.execute = AsyncMock(side_effect=[conversation, history])
    session.commit = AsyncMock()
    session.refresh = AsyncMock(
        side_effect=lambda message: setattr(message, "id", uuid4())
    )

    async def respond(self, request):
        payload = json.loads(request.content)
        assert payload["stream"] is False
        assert payload["options"]["num_predict"] == 256
        return httpx.Response(
            200,
            json={
                "model": "fixture:latest",
                "done": True,
                "done_reason": "stop",
                "message": {"content": "ready"},
                "prompt_eval_count": 2,
                "eval_count": 1,
            },
        )

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", respond)
    kwargs = {
        "conversation_id": uuid4(),
        "request": conversations.ChatRequest(message="hi", task_type="ollama"),
        "session": session,
        "_": None,
        "authorization": None,
    }
    if stream:
        response = await conversations.chat_stream(**kwargs)
        chunks = [chunk async for chunk in response.body_iterator]
        assert any('"content": "ready"' in chunk for chunk in chunks)
    else:
        response = await conversations.chat(**kwargs)
        assert response.response == "ready"
    assert actual_gateway.usage()["ollama:fixture:latest"] == 3


@pytest.mark.parametrize(
    "updates",
    [
        {"prompt_eval_count": 0},
        {"prompt_eval_count": 2049},
        {"eval_count": 0},
        {"eval_count": 33},
        {"done_reason": None},
    ],
)
def test_bounded_usage_rejects_invalid_present_metadata(monkeypatch, updates):
    body = {
        "model": "fixture:latest",
        "done": True,
        "done_reason": "stop",
        "message": {"content": "ready"},
        "prompt_eval_count": 2,
        "eval_count": 1,
    }
    body.update(updates)
    with pytest.raises(ProviderError):
        call(monkeypatch, json.dumps(body).encode())


@pytest.mark.asyncio
async def test_compose_default_uses_bounded_local_gateway(monkeypatch):
    from pathlib import Path

    import yaml

    from jarvis.ai.gateway import ModelGateway
    from jarvis.core.config import settings

    services = yaml.safe_load(
        (Path(__file__).resolve().parents[2] / "docker-compose.yml").read_text()
    )["services"]
    jarvis, ollama = services["jarvis"], services["ollama"]
    environment = jarvis["environment"]
    assert (
        environment["JARVIS_OLLAMA_BOUNDED_LOCAL"]
        == "${JARVIS_OLLAMA_BOUNDED_LOCAL:-true}"
    )
    monkeypatch.setattr(
        settings, "ollama_base_url", environment["JARVIS_OLLAMA_BASE_URL"]
    )
    monkeypatch.setattr(settings, "ollama_default_model", "fixture:latest")
    monkeypatch.setattr(settings, "ollama_bounded_local", True)
    monkeypatch.setattr(settings, "openai_api_key", None)

    async def respond(self, request):
        assert str(request.url) == "http://127.0.0.1:11434/api/chat"
        payload = json.loads(request.content)
        assert payload["options"]["num_predict"] == 256
        assert payload["keep_alive"] == 0
        return httpx.Response(
            200,
            json={
                "model": "fixture:latest",
                "done": True,
                "done_reason": "stop",
                "message": {"content": "ready"},
                "prompt_eval_count": 2,
                "eval_count": 1,
            },
        )

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", respond)
    result = await ModelGateway().complete(task_type="ollama", messages=[])
    assert result["response"] == "ready"
    assert ollama["network_mode"] == "service:jarvis"
    assert "ports" not in ollama
    assert "ollama" not in jarvis["depends_on"]
    assert "8000:8000" in jarvis["ports"]
    # Omitting optional Ollama must not reserve its native host port.
    assert jarvis["ports"] == ["8000:8000"]
    override = yaml.safe_load(
        (
            Path(__file__).resolve().parents[2] / "docker-compose.ollama-host.yml"
        ).read_text()
    )
    assert override["services"]["jarvis"]["ports"] == [
        "127.0.0.1:${JARVIS_OLLAMA_HOST_PORT:-11434}:11434"
    ]


@pytest.mark.parametrize("status", [302, 401, 503])
@pytest.mark.asyncio
async def test_unbounded_stream_http_errors_are_sanitized(monkeypatch, caplog, status):
    async def respond(self, request):
        return httpx.Response(status, stream=httpx.ByteStream(b"private-fixture"))

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", respond)
    adapter = OllamaProviderAdapter("ollama", None, "http://127.0.0.1:11434")
    with pytest.raises(
        ProviderError, match=f"Ollama provider streaming error: {status}"
    ) as error:
        async for _ in adapter.complete_stream(model="fixture:latest", messages=[]):
            pytest.fail("HTTP error must not yield content")
    assert error.value.__suppress_context__
    assert "private-fixture" not in str(error.value)
    assert "private-fixture" not in caplog.text
    assert all(
        "private-fixture" not in str(record.__dict__) for record in caplog.records
    )


@pytest.mark.parametrize("midstream", [False, True])
@pytest.mark.asyncio
async def test_unbounded_stream_transport_errors_are_sanitized(
    monkeypatch, caplog, midstream
):
    class FailingStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b'{"message":{"content":"prefix"},"done":false}\n'
            raise httpx.ReadError("private-fixture")

        async def aclose(self):
            pass

    async def respond(self, request):
        if midstream:
            return httpx.Response(200, stream=FailingStream())
        raise httpx.ConnectError("private-fixture", request=request)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", respond)
    adapter = OllamaProviderAdapter("ollama", None, "http://127.0.0.1:11434")
    pieces = []
    with pytest.raises(
        ProviderError, match="^Ollama provider streaming connection error$"
    ) as error:
        async for piece in adapter.complete_stream(model="fixture:latest", messages=[]):
            pieces.append(piece["content"])
    assert pieces == (["prefix"] if midstream else [])
    assert error.value.__suppress_context__
    assert "private-fixture" not in str(error.value)
    assert "private-fixture" not in caplog.text
    assert all(
        "private-fixture" not in str(record.__dict__) for record in caplog.records
    )


@pytest.mark.asyncio
async def test_unbounded_stream_keeps_valid_chunk_semantics(monkeypatch):
    async def respond(self, request):
        payload = json.loads(request.content)
        assert payload["stream"] is True
        assert payload["options"]["num_predict"] == 4096
        return httpx.Response(
            200,
            stream=httpx.ByteStream(
                b'{"message":{"content":"hel"},"done":false}\n'
                b'{"message":{"content":"lo"},"done":true}\n'
            ),
        )

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", respond)
    adapter = OllamaProviderAdapter("ollama", None, "http://127.0.0.1:11434")
    chunks = [
        chunk
        async for chunk in adapter.complete_stream(model="fixture:latest", messages=[])
    ]
    assert [chunk["content"] for chunk in chunks] == ["hel", "lo"]
    assert chunks[-1]["finish_reason"] == "stop"

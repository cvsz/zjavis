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
        b'"prompt_eval_count":2,"eval_count":1}',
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

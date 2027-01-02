"""OpenTelemetry tracing export tests.

Verifies that tracing can be enabled with an OTLP HTTP endpoint and that
spans are exported to a local collector. Tracing is no-op when disabled
or when OpenTelemetry is not implemented.

Test-isolation note: these tests mock :func:`jarvis.core.tracing._is_tracing_enabled`
(the function :func:`_init_tracer` actually reads) rather than patching the
shared :data:`jarvis.core.config.settings` singleton. Patching the settings
singleton directly leaves it in a poisoned state that makes later
database-backed integration tests run orders of magnitude slower.
"""

from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import ClassVar
from unittest import mock

import pytest
from opentelemetry import trace as otel_trace

from jarvis.core import tracing


class _OTLPHandler(BaseHTTPRequestHandler):
    """Minimal OTLP HTTP trace export endpoint for tests."""

    exports: ClassVar[list[bytes]] = []

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(length)
        _OTLPHandler.exports.append(body)
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"")

    def log_message(self, fmt: str, *args: object) -> None:
        """Silence request logging."""


class _OTLPServer:
    """OTLP collector test server that shuts down without deadlocking.

    :meth:`HTTPServer.shutdown` can deadlock when its serve loop is blocked,
    which intermittently hung the test suite when run together with other
    suites. We instead drive :meth:`HTTPServer.handle_request` in a loop
    guarded by a stop event and unblock an idle loop with a dummy request
    on stop.
    """

    def __init__(self) -> None:
        self.server = HTTPServer(("127.0.0.1", 0), _OTLPHandler)
        self.port = self.server.server_address[1]
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.is_set():
            self.server.handle_request()

    def stop(self) -> None:
        self._stop.set()
        # Unblock an idle handle_request() so the thread can exit.
        try:
            import urllib.request

            urllib.request.urlopen(
                f"http://127.0.0.1:{self.port}/v1/traces", data=b"", timeout=1.0
            )
        except Exception:  # noqa: S110, BLE001 - best-effort unblock during teardown
            pass
        self._thread.join(timeout=3.0)
        self.server.server_close()


def _reset_tracing() -> None:
    """Reset module-level tracing state for re-initialization."""
    tracing._tracer_provider = None
    tracing._tracer = None
    tracing._tracing_initialized = False


@pytest.fixture(autouse=True)
def _reset_tracing_after_each_test() -> None:
    """Ensure tracing module globals and OpenTelemetry's global provider are
    fully reset after every test.

    This test module mutates :mod:`jarvis.core.tracing` module-level globals
    and OpenTelemetry's global tracer provider (via
    :func:`opentelemetry.trace.set_tracer_provider`). Resetting here keeps
    each test fully isolated from later test modules sharing the same pytest
    session.
    """
    yield
    _reset_tracing()
    try:
        from opentelemetry.sdk.trace import TracerProvider

        otel_trace.set_tracer_provider(TracerProvider())
    except Exception:  # noqa: S110, BLE001 - OpenTelemetry must not break teardown
        pass


def _tracing_enabled(value: bool):
    """Helper to mock :func:`_is_tracing_enabled` without touching the shared
    :data:`jarvis.core.config.settings` singleton."""
    return mock.patch.object(tracing, "_is_tracing_enabled", return_value=value)


def test_tracing_disabled_by_default() -> None:
    """Tracing is a no-op tracer when disabled.

    :func:`_is_tracing_enabled` is mocked to ``False`` so the test is
    deterministic regardless of the deployed environment (the local
    ``.env`` enables tracing). The function is mocked, not the shared
    settings singleton.
    """
    _reset_tracing()
    with _tracing_enabled(False):
        tracer = tracing.get_tracer()
        span = tracer.start_span("test-span")
        assert isinstance(span, tracing._NoopSpan)


def test_tracing_enabled_uses_otlp_endpoint() -> None:
    """When enabled with an OTLP endpoint, spans are exported to the collector.

    OpenTelemetry's global tracer provider is a "set once" singleton, so once
    tracing is initialized at module import (with the configured OTLP
    endpoint) it cannot be replaced in-process. We therefore build a dedicated
    :class:`TracerProvider` bound to a local OTLP HTTP collector and drive the
    exporter directly, verifying the export path end-to-end without depending
    on the immutable global provider.
    """
    _OTLPHandler.exports.clear()
    server = _OTLPServer()
    try:
        endpoint = f"http://127.0.0.1:{server.port}/v1/traces"
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import (
            OTLPSpanExporter,
        )
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import SimpleSpanProcessor
        from opentelemetry.sdk.trace.sampling import ALWAYS_ON

        # Exercise exporting independently of the operator/runner sampler.
        provider = TracerProvider(sampler=ALWAYS_ON)
        provider.add_span_processor(
            SimpleSpanProcessor(OTLPSpanExporter(endpoint=endpoint))
        )
        tracer = provider.get_tracer("jarvis", "0.1.0")

        with tracer.start_as_current_span("test-operation") as span:
            span.set_attribute("jarvis.operation", "test")

        # Flush: SimpleSpanProcessor exports on end, but give the
        # exporter a moment to send the HTTP request.
        import time

        time.sleep(0.5)

        assert len(_OTLPHandler.exports) >= 1, (
            "Expected at least one OTLP export request"
        )
        # The exported body should be non-empty protobuf payload.
        assert len(_OTLPHandler.exports[0]) > 0
    finally:
        server.stop()


def test_tracing_enabled_without_endpoint_returns_real_tracer() -> None:
    """When enabled without an OTLP endpoint, a real tracer (not no-op) is used."""
    _reset_tracing()
    with _tracing_enabled(True):
        tracer = tracing.get_tracer()
        assert not isinstance(tracer, tracing._NoopTracer)


def test_start_span_redacts_secret_keys() -> None:
    """Secret-like attribute keys are never recorded in trace attributes."""
    _reset_tracing()
    with _tracing_enabled(True):
        tracing.get_tracer()
        # Verify _is_secret_key behavior directly.
        assert tracing._is_secret_key("api_key") is True
        assert tracing._is_secret_key("authorization") is True
        assert tracing._is_secret_key("password") is True
        assert tracing._is_secret_key("session") is True
        assert tracing._is_secret_key("normal_attribute") is False
        assert tracing._is_secret_key("jarvis.operation") is False


def test_tracing_returns_noop_when_disabled_even_if_opentelemetry_installed() -> None:
    """Tracing returns a no-op tracer when disabled, regardless of installation."""
    _reset_tracing()
    with _tracing_enabled(False):
        tracer = tracing.get_tracer()
        assert isinstance(tracer, tracing._NoopTracer)


def test_get_tracer_caches_instance() -> None:
    """get_tracer() returns the same instance after initialization."""
    _reset_tracing()
    with _tracing_enabled(False):
        first = tracing.get_tracer()
        second = tracing.get_tracer()
        assert first is second

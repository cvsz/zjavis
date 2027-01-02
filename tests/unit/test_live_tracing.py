"""Verify actual HTTP middleware and lifecycle, not an isolated exporter."""

import logging
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

from opentelemetry import trace
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import (
    ExportTraceServiceRequest,
)
from starlette.testclient import TestClient

from jarvis.api.main import create_app
from jarvis.core.config import settings


def test_request_spans_export_on_lifespan_shutdown(monkeypatch, caplog):
    spans = []

    class Receiver(BaseHTTPRequestHandler):
        def do_POST(self):
            request = ExportTraceServiceRequest()
            request.ParseFromString(
                self.rfile.read(int(self.headers["Content-Length"]))
            )
            spans.extend(
                span
                for resource in request.resource_spans
                for scope in resource.scope_spans
                for span in scope.spans
            )
            self.send_response(200)
            self.end_headers()

        def log_message(self, *args):
            pass

    receiver = HTTPServer(("127.0.0.1", 0), Receiver)
    thread = threading.Thread(target=receiver.serve_forever, daemon=True)
    thread.start()
    old_provider = trace.get_tracer_provider()
    try:
        monkeypatch.setattr(settings, "tracing_enabled", True)
        monkeypatch.setattr(
            settings,
            "otlp_endpoint",
            f"http://127.0.0.1:{receiver.server_address[1]}/v1/traces",
        )
        caplog.set_level(logging.INFO, logger="jarvis.api.main")
        with TestClient(create_app()) as client:
            response = client.get(
                "/qualification-only-raw-path?raw=qualification-only-query",
                headers={"X-Request-ID": "qualification-only-client-id"},
            )
            assert response.status_code == 404
            assert response.headers["X-Request-ID"] == "qualification-only-client-id"
            correlation = response.headers["X-Correlation-ID"]
            assert len(correlation) == 32
            int(correlation, 16)
        assert trace.get_tracer_provider() is old_provider
        assert spans
        attrs = {
            item.key: item.value.string_value
            for span in spans
            for item in span.attributes
            if item.value.HasField("string_value")
        }
        assert attrs["http.route"] == "unmatched"
        assert attrs["http.request.method"] == "GET"
        assert attrs["jarvis.correlation_id"] == correlation
        serialized = repr(spans)
        assert "qualification-only-raw-path" not in serialized
        assert "qualification-only-query" not in serialized
        assert "qualification-only-client-id" not in serialized
        messages = [r.getMessage() for r in caplog.records]
        assert any(correlation in message for message in messages)
        assert all("qualification-only-client-id" not in msg for msg in messages)
    finally:
        receiver.shutdown()
        receiver.server_close()
        thread.join(timeout=3)


def test_invalid_or_oversized_request_ids_replaced():
    with TestClient(create_app()) as client:
        for value in ("a" * 129, "contains spaces", "unsafe/marker"):
            response = client.get("/health", headers={"X-Request-ID": value})
            assert response.status_code == 200
            generated = response.headers["X-Request-ID"]
            assert len(generated) == 32
            int(generated, 16)
            assert generated != value


def test_no_default_or_insecure_remote_exporter(monkeypatch):
    from jarvis.core.tracing import ApplicationTracing

    monkeypatch.setattr(settings, "tracing_enabled", True)
    for endpoint in (
        None,
        "http://example.invalid/v1/traces",
        "https://user:password@example.invalid/v1/traces",
    ):
        monkeypatch.setattr(settings, "otlp_endpoint", endpoint)
        tracing = ApplicationTracing()
        assert tracing.provider is None


def test_configured_collector_redirect_is_not_followed(monkeypatch):
    requests = []

    class RedirectReceiver(BaseHTTPRequestHandler):
        def do_POST(self):
            requests.append(self.path)
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(302)
            self.send_header(
                "Location",
                f"http://127.0.0.1:{self.server.server_address[1]}/unapproved",
            )
            self.end_headers()

        def log_message(self, *args):
            pass

    receiver = HTTPServer(("127.0.0.1", 0), RedirectReceiver)
    thread = threading.Thread(target=receiver.serve_forever, daemon=True)
    thread.start()
    try:
        monkeypatch.setattr(settings, "tracing_enabled", True)
        monkeypatch.setattr(
            settings,
            "otlp_endpoint",
            f"http://127.0.0.1:{receiver.server_address[1]}/v1/traces",
        )
        with TestClient(create_app()) as client:
            assert client.get("/health").status_code == 200
        assert "/v1/traces" in requests
        assert "/unapproved" not in requests
    finally:
        receiver.shutdown()
        receiver.server_close()
        thread.join(timeout=3)


def test_entrypoint_uses_safe_structured_request_logs(monkeypatch):
    from jarvis import __main__

    calls = []
    monkeypatch.setattr(
        __main__.uvicorn, "run", lambda *args, **kwargs: calls.append(kwargs)
    )
    __main__.main()
    assert calls[0]["access_log"] is False

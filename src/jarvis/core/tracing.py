"""Distributed tracing via OpenTelemetry.

Provides a tracer provider and helper functions for emitting spans across
API requests, model gateway calls, agent executions, tool calls, and
database operations. Traces are exported to an OpenTelemetry collector
when configured; otherwise a no-op tracer is used so the application
remains functional without observability infrastructure.

Per javis-blueprint.md section 17.2, trace and correlation identifiers
are propagated across API requests, model calls, agent executions, tool
calls, events, database operations, and approval workflows. Secrets,
raw credentials, and unnecessary private content are never recorded in
telemetry.
"""

from __future__ import annotations

from contextlib import nullcontext
from typing import Any, Self
from urllib.parse import urlsplit

from jarvis.core.config import settings
from jarvis.core.logging import get_logger

logger = get_logger(__name__)

# Lazily initialized tracer provider
_tracer_provider: Any = None
_tracer: Any = None
_tracing_initialized: bool = False


def _is_tracing_enabled() -> bool:
    """Return True if OpenTelemetry tracing is explicitly enabled."""
    return bool(settings.tracing_enabled)


def _init_tracer() -> Any:
    """Initialize the OpenTelemetry tracer if available and enabled.

    Returns a tracer instance (no-op if OpenTelemetry is not installed
    or tracing is disabled). Never raises: failure to initialize tracing
    must not prevent the application from starting.
    """
    global _tracer_provider, _tracer, _tracing_initialized

    if _tracing_initialized:
        return _tracer

    _tracing_initialized = True

    if not _is_tracing_enabled():
        logger.info(
            "OpenTelemetry tracing disabled (set JARVIS_TRACING_ENABLED=true to enable)"
        )
        _tracer = _NoopTracer()
        return _tracer

    try:
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import (
            ConsoleSpanExporter,
            SimpleSpanProcessor,
        )

        _tracer_provider = TracerProvider()
        # Export to console by default; configure an OTLP exporter via
        # JARVIS_OTLP_ENDPOINT for production use.
        otlp_endpoint = settings.otlp_endpoint
        exporter: Any
        if otlp_endpoint:
            from opentelemetry.exporter.otlp.proto.http.trace_exporter import (
                OTLPSpanExporter,
            )

            exporter = OTLPSpanExporter(endpoint=otlp_endpoint)
        else:
            exporter = ConsoleSpanExporter()

        _tracer_provider.add_span_processor(SimpleSpanProcessor(exporter))
        _tracer = _tracer_provider.get_tracer("jarvis", "0.1.0")
        logger.info("OpenTelemetry tracing initialized")
    except ImportError:
        logger.warning(
            "OpenTelemetry not installed; tracing disabled. "
            "Install opentelemetry-sdk and opentelemetry-exporter-otlp to enable."
        )
        _tracer = _NoopTracer()
    except Exception as exc:  # noqa: BLE001 - tracing must not break startup
        logger.warning(
            "Failed to initialize OpenTelemetry tracing",
            extra={"error": str(exc)},
        )
        _tracer = _NoopTracer()

    return _tracer


def get_tracer() -> Any:
    """Return the OpenTelemetry tracer, initializing it on first call.

    The returned object supports ``start_as_current_span(name)`` as a
    context manager. If tracing is unavailable, a no-op tracer is
    returned so callers can use the same API without conditional logic.
    """
    if _tracer is None:
        _init_tracer()
    return _tracer or _NoopTracer()


def start_span(name: str, attributes: dict[str, Any] | None = None) -> Any:
    """Start a new trace span with optional attributes.

    Secrets and private data must never be included in attributes.
    """
    tracer = get_tracer()
    span = tracer.start_span(name)
    if attributes:
        for key, value in attributes.items():
            # Never record secret-like keys
            if _is_secret_key(key):
                continue
            try:
                span.set_attribute(key, str(value))
            except Exception:  # noqa: BLE001 - best effort
                logger.debug(
                    "Failed to set trace attribute",
                    extra={"key": key},
                )
    return span


def _is_secret_key(key: str) -> bool:
    """Return True if a telemetry attribute key looks secret-like."""
    secret_keys = (
        "password",
        "passwd",
        "secret",
        "token",
        "api_key",
        "apikey",
        "authorization",
        "credential",
        "private_key",
        "session",
        "cookie",
        "jwt",
        "refresh_token",
        "access_token",
    )
    lower = key.lower()
    return any(s in lower for s in secret_keys)


class _NoopSpan:
    """A no-op span that supports the context manager protocol."""

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def set_attribute(self, key: str, value: Any) -> None:
        return None

    def set_status(self, *args: object, **kwargs: object) -> None:
        return None

    def end(self) -> None:
        return None


class _NoopTracer:
    """A no-op tracer used when OpenTelemetry is unavailable or disabled."""

    def start_span(self, name: str, *args: object, **kwargs: object) -> _NoopSpan:
        return _NoopSpan()

    def start_as_current_span(
        self, name: str, *args: object, **kwargs: object
    ) -> _NoopSpan:
        return _NoopSpan()


class _LazyTracer:
    """Keep legacy helper imports side-effect-free."""

    def __getattr__(self, name: str) -> Any:
        return getattr(get_tracer(), name)


tracer = _LazyTracer()


class ApplicationTracing:
    """A provider owned by an individual application's lifespan.

    Request spans carry only bounded server-owned fields. The provider never
    replaces OpenTelemetry's process-global provider.
    """

    def __init__(self) -> None:
        self.provider: Any = None
        self.tracer: Any = None
        if not settings.tracing_enabled or not settings.otlp_endpoint:
            return
        endpoint = settings.otlp_endpoint
        try:
            parsed = urlsplit(endpoint)
            # Plain HTTP is only acceptable for a literal loopback collector.
            if (
                not parsed.hostname
                or parsed.username is not None
                or parsed.password is not None
                or parsed.query
                or parsed.fragment
                or not parsed.path
                or not (
                    parsed.scheme == "https"
                    or (
                        parsed.scheme == "http"
                        and parsed.hostname in ("127.0.0.1", "::1")
                    )
                )
            ):
                logger.warning("OpenTelemetry endpoint rejected")
                return
            import requests
            from opentelemetry.exporter.otlp.proto.http.trace_exporter import (
                OTLPSpanExporter,
            )
            from opentelemetry.sdk.resources import Resource
            from opentelemetry.sdk.trace import TracerProvider
            from opentelemetry.sdk.trace.export import BatchSpanProcessor

            class DirectSession(requests.Session):
                """Do not inherit proxies or follow collector redirects."""

                def send(self, request: Any, **kwargs: Any) -> Any:
                    if request.url != endpoint:
                        raise requests.RequestException("Unexpected telemetry target")
                    kwargs["allow_redirects"] = False
                    return super().send(request, **kwargs)

            session = DirectSession()
            session.trust_env = False
            exporter = OTLPSpanExporter(
                endpoint=endpoint,
                session=session,
                headers={"User-Agent": "jarvis-otlp"},
                timeout=2.0,
            )
            self.provider = TracerProvider(
                resource=Resource({"service.name": "jarvis"})
            )
            self.provider.add_span_processor(
                BatchSpanProcessor(
                    exporter,
                    max_queue_size=256,
                    max_export_batch_size=64,
                    schedule_delay_millis=500,
                    export_timeout_millis=2000,
                )
            )
            self.tracer = self.provider.get_tracer("jarvis.http", "0.1.0")
            logger.info("OpenTelemetry tracing initialized")
        except Exception:  # noqa: BLE001 - telemetry is optional
            logger.warning("OpenTelemetry tracing initialization failed")
            self.shutdown()

    def request_span(self) -> Any:
        """Suppress exception text and stack traces from untrusted requests."""
        if self.tracer is None:
            return nullcontext(None)
        return self.tracer.start_as_current_span(
            "http.request",
            record_exception=False,
            set_status_on_exception=False,
        )

    def shutdown(self) -> None:
        """Flush and close the owned provider; no global lifecycle mutation."""
        if self.provider is None:
            return
        provider, self.provider, self.tracer = self.provider, None, None
        try:
            if not provider.force_flush(timeout_millis=3000):
                logger.warning("OpenTelemetry trace flush timed out")
        except Exception:  # noqa: BLE001 - telemetry cannot fail application shutdown
            logger.warning("OpenTelemetry trace flush failed")
        finally:
            try:
                provider.shutdown()
            except Exception:  # noqa: BLE001 - optional telemetry cleanup
                logger.warning("OpenTelemetry trace shutdown failed")


__all__ = [
    "get_tracer",
    "is_tracing_initialized",
    "start_span",
    "tracer",
]


def is_tracing_initialized() -> bool:
    """Return True if the tracer has been initialized."""
    return _tracing_initialized

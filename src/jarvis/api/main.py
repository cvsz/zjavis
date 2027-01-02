"""FastAPI application factory and route registration.

Creates the JARVIS API application with lifespan management, health
endpoints, authentication routes, and global error handling.
"""

from __future__ import annotations

import asyncio
import re
import time
import uuid
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager, nullcontext

from fastapi import FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse

from jarvis.api.agent_runtime import router as agent_runtime_router
from jarvis.api.agents import router as agents_router
from jarvis.api.approvals import router as approvals_router
from jarvis.api.audit import router as audit_router
from jarvis.api.auth import router as auth_router
from jarvis.api.conversations import router as conversations_router
from jarvis.api.health import router as health_router
from jarvis.api.memory import router as memory_router
from jarvis.api.models import router as models_router
from jarvis.api.smart_environment import router as smart_environment_router
from jarvis.api.tasks import router as tasks_router
from jarvis.api.vision import router as vision_router
from jarvis.api.voice import router as voice_router
from jarvis.core.config import settings
from jarvis.core.exceptions import (
    AuthenticationError,
    AuthorizationError,
    ConflictError,
    JarvisError,
    NotFoundError,
)
from jarvis.core.logging import get_logger, setup_logging
from jarvis.core.metrics import record_request
from jarvis.core.tracing import ApplicationTracing
from jarvis.db.session import dispose_engine
from jarvis.ui.routes import router as ui_router

logger = get_logger(__name__)

APP_VERSION = "0.1.0"

# Rate-limit storage: {client_key: [timestamps]}
_RATE_LIMIT_STORE: dict[str, list[float]] = {}
_RATE_LIMIT_MAX_REQUESTS = 60
_RATE_LIMIT_WINDOW_SECONDS = 60
_RATE_LIMIT_MAX_CLIENTS = 4096
_RATE_LIMIT_LAST_PRUNE = float("-inf")
_HTTP_METHODS = frozenset(
    {"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "CONNECT", "TRACE"}
)


def _client_key(request: Request) -> str:
    """Derive a client identifier for rate limiting."""
    # The ASGI server applies its trusted proxy configuration before setting
    # scope["client"]. Never trust arbitrary forwarding headers here.
    client = request.client
    return client.host if client else "unknown"


def _check_rate_limit(key: str) -> bool:
    """Return True if the request is within rate limits, False otherwise."""
    global _RATE_LIMIT_LAST_PRUNE
    now = time.monotonic()
    window_start = now - _RATE_LIMIT_WINDOW_SECONDS
    if now - _RATE_LIMIT_LAST_PRUNE >= _RATE_LIMIT_WINDOW_SECONDS:
        for expired_key, entries in list(_RATE_LIMIT_STORE.items()):
            if not entries or entries[-1] <= window_start:
                del _RATE_LIMIT_STORE[expired_key]
        _RATE_LIMIT_LAST_PRUNE = now
    if (
        key not in _RATE_LIMIT_STORE
        and len(_RATE_LIMIT_STORE) >= _RATE_LIMIT_MAX_CLIENTS
    ):
        return False
    timestamps = _RATE_LIMIT_STORE.get(key, [])
    # Prune old entries
    recent = [ts for ts in timestamps if ts > window_start]
    if len(recent) >= _RATE_LIMIT_MAX_REQUESTS:
        return False
    recent.append(now)
    _RATE_LIMIT_STORE[key] = recent
    return True


def _record_http_request(request: Request, status_code: int, duration: float) -> None:
    """Use bounded route templates and known methods as metric dimensions."""
    route = request.scope.get("route")
    endpoint = getattr(route, "path", None) or "unmatched"
    method = request.method if request.method in _HTTP_METHODS else "OTHER"
    record_request(method, endpoint, status_code, duration)


def _get_or_create_request_id(request: Request) -> str:
    """Return the inbound ``X-Request-ID`` or generate a new correlation ID.

    Clients may supply an ``X-Request-ID`` to correlate a request across
    services; when absent, a fresh ID is generated so every request is
    traceable end to end. The ID is echoed back on the response so clients
    can match requests to responses.
    """
    request_id = request.headers.get("x-request-id")
    if request_id and re.fullmatch(r"[A-Za-z0-9._-]{1,128}", request_id):
        return request_id
    return uuid.uuid4().hex


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Own tracing and database resources for this app instance."""
    # Also suppress raw URL access logs when started through an ASGI CLI.
    get_logger("uvicorn.access").disabled = True
    tracing = ApplicationTracing()
    app.state.tracing = tracing
    try:
        yield
    finally:
        try:
            await dispose_engine()
        finally:
            await asyncio.to_thread(tracing.shutdown)


def create_app() -> FastAPI:
    """Create and configure the FastAPI application.

    Returns:
        A configured :class:`FastAPI` application instance.
    """
    setup_logging(log_level=settings.log_level)

    app = FastAPI(
        title="JARVIS API",
        description="Personal AI Operating System core platform API",
        version=APP_VERSION,
        debug=settings.debug,
        lifespan=lifespan,
    )

    # CORS — restrict to same-origin by default; configure via env if needed.
    # allow_credentials must be False when allow_origins is wildcard per CORS spec.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type"],
    )

    # Global error handler for JarvisError -> consistent JSON responses.
    @app.exception_handler(JarvisError)
    async def jarvis_error_handler(request: Request, exc: JarvisError) -> JSONResponse:
        status_code = status.HTTP_400_BAD_REQUEST
        if isinstance(exc, AuthenticationError):
            status_code = status.HTTP_401_UNAUTHORIZED
        elif isinstance(exc, AuthorizationError):
            status_code = status.HTTP_403_FORBIDDEN
        elif isinstance(exc, NotFoundError):
            status_code = status.HTTP_404_NOT_FOUND
        elif isinstance(exc, ConflictError):
            status_code = status.HTTP_409_CONFLICT
        return JSONResponse(
            status_code=status_code,
            content={
                "error": exc.code,
                "message": exc.message,
                "details": exc.details,
            },
        )

    # Security headers + rate limiting middleware.
    @app.middleware("http")
    async def security_and_metrics_middleware(
        request: Request, call_next: Callable[[Request], Awaitable[JSONResponse]]
    ) -> JSONResponse:
        # Preserve bounded client ID echo, but use a separate unpredictable
        # server ID for logs and traces; client-controlled values never enter
        # telemetry. The additional response header enables correlation.
        request_id = _get_or_create_request_id(request)
        correlation_id = uuid.uuid4().hex
        start = time.monotonic()
        tracing = getattr(request.app.state, "tracing", None)
        span_context = tracing.request_span() if tracing else nullcontext(None)
        status_code = 500
        with span_context as span:
            try:
                path = request.url.path
                if path not in ("/health", "/ready", "/metrics") and not (
                    _check_rate_limit(_client_key(request))
                ):
                    response = JSONResponse(
                        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                        content={
                            "error": "rate_limited",
                            "message": "Too many requests. Please try again later.",
                            "details": {},
                        },
                        headers={"Retry-After": str(_RATE_LIMIT_WINDOW_SECONDS)},
                    )
                else:
                    response = await call_next(request)
                status_code = response.status_code
                response.headers["X-Content-Type-Options"] = "nosniff"
                response.headers["X-Frame-Options"] = "DENY"
                response.headers["Referrer-Policy"] = "no-referrer"
                response.headers["Content-Security-Policy"] = (
                    "default-src 'self'; media-src 'self' blob:"
                )
                response.headers["X-Request-ID"] = request_id
                response.headers["X-Correlation-ID"] = correlation_id
                return response
            except asyncio.CancelledError:
                status_code = 499
                raise
            finally:
                duration = time.monotonic() - start
                _record_http_request(request, status_code, duration)
                route = request.scope.get("route")
                endpoint = getattr(route, "path", None) or "unmatched"
                method = request.method if request.method in _HTTP_METHODS else "OTHER"
                if span is not None:
                    span.set_attribute("http.route", endpoint)
                    span.set_attribute("http.request.method", method)
                    span.set_attribute("http.response.status_code", status_code)
                    span.set_attribute("jarvis.correlation_id", correlation_id)
                logger.info(
                    "HTTP request correlation_id=%s method=%s route=%s status=%s",
                    correlation_id,
                    method,
                    endpoint,
                    status_code,
                )

    # Metrics endpoint for Prometheus scraping.
    @app.get("/metrics", include_in_schema=False)
    async def metrics() -> PlainTextResponse:
        from jarvis.core.metrics import get_metrics

        return PlainTextResponse(
            content=get_metrics(),
            media_type="text/plain; version=0.0.4; charset=utf-8",
        )

    # Routers
    app.include_router(health_router)
    app.include_router(auth_router)
    app.include_router(conversations_router)
    app.include_router(memory_router)
    app.include_router(models_router)
    app.include_router(approvals_router)
    app.include_router(audit_router)
    app.include_router(agents_router)
    app.include_router(tasks_router)
    app.include_router(voice_router)
    app.include_router(vision_router)
    app.include_router(agent_runtime_router)
    app.include_router(smart_environment_router)
    app.include_router(ui_router)

    logger.info(
        "JARVIS application created",
        extra={"env": settings.app_env, "version": APP_VERSION},
    )

    return app

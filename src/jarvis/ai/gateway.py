"""Model gateway: provider abstraction, model registry, and routing.

Per javis-blueprint.md section 4, all model access must pass through
this gateway. Application modules must not embed provider credentials
or APIs. Cloud fallback is disabled by default.
"""

from __future__ import annotations

import time
from collections.abc import AsyncIterator
from typing import TYPE_CHECKING, Any

from jarvis.ai.context import assemble_context, estimate_budget_usage, estimate_tokens
from jarvis.ai.provider import (
    LocalProviderAdapter,
    ModelCapability,
    ModelRoute,
    OllamaProviderAdapter,
    OpenAIProviderAdapter,
    ProviderAdapter,
)
from jarvis.core.config import settings
from jarvis.core.exceptions import ProviderError
from jarvis.core.logging import get_logger

if TYPE_CHECKING:
    from jarvis.ai.budget import Reservation

logger = get_logger(__name__)


class ModelGateway:
    """Routes model requests through provider adapters.

    Responsibilities per blueprint §4:
    - Provider registry and model registry
    - Model routing by task requirements
    - Request/response validation
    - Timeout and retry policy
    - Rate and budget limits
    - Usage accounting
    - Data classification enforcement
    """

    def __init__(self) -> None:
        self._providers: dict[str, ProviderAdapter] = {}
        self._models: dict[str, ModelCapability] = {}
        self._routes: dict[str, ModelRoute] = {}
        self._usage: dict[str, int] = {}
        self._reserved: dict[str, int] = {}
        self._window_start = time.monotonic()
        self.logger = get_logger(__name__)

        # Register local provider (always available, no credentials needed)
        self.register_provider("local", LocalProviderAdapter("local", None))
        self._models["local-model"] = ModelCapability(
            name="local-model",
            tool_calling=False,
            structured_output=False,
            streaming=False,
            vision=False,
            max_context_tokens=4096,
        )
        self._routes["default"] = ModelRoute(
            provider="local",
            model="local-model",
            capability=self._models["local-model"],
        )

        # Register OpenAI provider if credentials available
        if settings.openai_api_key:
            self.register_provider(
                "openai",
                OpenAIProviderAdapter(
                    "openai", settings.openai_api_key, settings.openai_base_url
                ),
            )
            self._models["gpt-3.5-turbo"] = ModelCapability(
                name="gpt-3.5-turbo",
                tool_calling=True,
                structured_output=True,
                streaming=True,
                vision=False,
                max_context_tokens=4096,
            )
            self._models["gpt-4"] = ModelCapability(
                name="gpt-4",
                tool_calling=True,
                structured_output=True,
                streaming=True,
                vision=False,
                max_context_tokens=8192,
            )
            self.logger.info("OpenAI provider registered")

        # Register Ollama provider if configured
        if settings.ollama_base_url:
            ollama_model = settings.ollama_default_model or "llama3"
            self.register_provider(
                "ollama",
                OllamaProviderAdapter("ollama", None, settings.ollama_base_url),
            )
            self._models[ollama_model] = ModelCapability(
                name=ollama_model,
                tool_calling=False,
                structured_output=False,
                streaming=True,
                vision=False,
                max_context_tokens=8192,
            )
            self._routes["ollama"] = ModelRoute(
                provider="ollama",
                model=ollama_model,
                capability=self._models[ollama_model],
            )
            self.logger.info(
                "Ollama provider registered",
                extra={"model": ollama_model},
            )

        self._configure_default_route()

        if settings.cloud_fallback_enabled:
            self.logger.warning(
                "Cloud model fallback is ENABLED. Private data may egress to external providers.",
            )
        else:
            self.logger.info(
                "Cloud model fallback disabled (default per blueprint §4.2)"
            )

    def _configure_default_route(self) -> None:
        """Resolve configured provider/model exactly; never fall back on bad configuration."""
        provider = settings.default_provider
        model = settings.default_model
        if provider == "local" and model == "local-model":
            return
        if provider == "ollama":
            route = self._routes.get("ollama")
            if route is not None and model == route.model:
                self._routes["default"] = route
                return
        elif (
            provider == "openai"
            and settings.cloud_fallback_enabled
            and provider in self._providers
            and model in {"gpt-3.5-turbo", "gpt-4"}
        ):
            self._routes["default"] = ModelRoute(
                provider=provider, model=model, capability=self._models[model]
            )
            return
        # Keep the service inspectable, but fail before provider I/O.
        self._routes.pop("default", None)
        self.logger.warning("Invalid default model gateway configuration")

    def register_provider(self, name: str, adapter: ProviderAdapter) -> None:
        """Register a model provider adapter.

        Args:
            name: Provider identifier.
            adapter: The provider adapter instance.
        """
        self._providers[name] = adapter
        self.logger.info("Provider registered", extra={"provider": name})

    def register_model(self, model: str, capability: ModelCapability) -> None:
        """Register a model and its capabilities.

        Args:
            model: Model name.
            capability: Capability metadata.
        """
        self._models[model] = capability
        self.logger.info(
            "Model registered",
            extra={"model": model, "tool_calling": capability.tool_calling},
        )

    def register_route(self, task_type: str, route: ModelRoute) -> None:
        """Register a route for a task type.

        Args:
            task_type: Task type identifier.
            route: Route configuration.
        """
        self._routes[task_type] = route
        self.logger.info(
            "Route registered",
            extra={
                "task_type": task_type,
                "provider": route.provider,
                "model": route.model,
            },
        )

    @staticmethod
    def require_enabled() -> None:
        """Fail closed in production before routing, persistence or inference."""
        if settings.app_env == "production" and not settings.model_gateway_enabled:
            raise ProviderError("Model gateway is disabled")

    def route(self, *, task_type: str = "default") -> ModelRoute:
        """Select a model route for the given task type.

        Args:
            task_type: The type of task being routed.

        Returns:
            A :class:`ModelRoute` with provider, model, and capability.

        Raises:
            ProviderError: If no route exists for the task type.
        """
        self.require_enabled()
        if "default" not in self._routes:
            raise ProviderError("Default model gateway configuration is invalid")
        route = self._routes.get(task_type)
        # Explicit provider names must not be treated as generic task classes.
        if route is None and task_type in {"local", "ollama", "openai"}:
            default = self._routes.get("default")
            if default is not None and task_type == default.provider:
                return default
            raise ProviderError("Requested model provider is unavailable")
        route = route or self._routes.get("default")
        if route is None:
            raise ProviderError(f"No model route for task type: {task_type}")
        return route

    def _roll_window(self) -> None:
        # Preserve in-flight reservations across a window boundary.
        if (
            time.monotonic() - self._window_start
            >= settings.model_gateway_budget_window_seconds
        ):
            self._usage.clear()
            self._window_start = time.monotonic()

    def _check_budget(
        self, provider: str, model: str, estimated_tokens: int = 0
    ) -> None:
        """Check budget limits before allowing a request.

        Args:
            provider: Provider name.
            model: Model name.
            estimated_tokens: Estimated tokens for the request.

        Raises:
            ProviderError: If budget is exceeded.
        """
        if not settings.model_gateway_budget_enabled:
            return
        if (
            settings.model_gateway_budget_window_seconds < 1
            or settings.model_gateway_budget_limit < 1
        ):
            raise ProviderError("Invalid model budget configuration")

        self._roll_window()
        current_usage = sum(self._usage.values()) + sum(self._reserved.values())
        budget = settings.model_gateway_budget_limit

        metrics = estimate_budget_usage(current_usage + estimated_tokens, budget)
        if metrics["exceeded"]:
            raise ProviderError(
                f"Budget exceeded for {provider}:{model}. "
                f"Used: {metrics['used']}, Limit: {metrics['limit']}"
            )

    def _assemble(
        self,
        route: ModelRoute,
        messages: list[dict[str, Any]],
        kwargs: dict[str, Any],
        *,
        bounded: bool = False,
    ) -> tuple[list[dict[str, Any]], int]:
        # Bound work done before context selection. Chat accepts text messages only.
        if len(messages) > 1000:
            raise ProviderError("Too many context messages")
        total_chars = 0
        for message in messages:
            content = message.get("content")
            if not isinstance(content, str) or len(content) > 65536:
                raise ProviderError("Invalid context message content")
            total_chars += len(content)
            if total_chars > 262144:
                raise ProviderError("Context size limit exceeded")
        context_limit = route.capability.max_context_tokens
        if bounded:
            context_limit = min(context_limit, 2048)
        default_prediction = 256 if bounded else settings.max_tokens
        prediction = kwargs.setdefault(
            "max_tokens", min(default_prediction, max(1, context_limit // 2))
        )
        if type(prediction) is not int or not 1 <= prediction < context_limit:
            raise ProviderError("Invalid prediction budget")
        if bounded and prediction > 256:
            raise ProviderError("Invalid local prediction budget")
        input_budget = context_limit - prediction
        assembled = assemble_context(messages, max_tokens=input_budget)
        if messages and not assembled:
            raise ProviderError("Latest context message exceeds available context")
        estimated = sum(estimate_tokens(m["content"]) for m in assembled)
        return assembled, estimated

    def _reserve(
        self, route: ModelRoute, estimated: int, kwargs: dict[str, Any]
    ) -> int:
        # A synchronous check-and-reserve is atomic within one async worker.
        requested = kwargs.setdefault("max_tokens", settings.max_tokens)
        if (
            type(requested) is not int
            or not 1 <= requested <= route.capability.max_context_tokens
        ):
            raise ProviderError("Invalid prediction budget")
        reserved = max(1, estimated) + requested
        self._check_budget(route.provider, route.model, reserved)
        key = f"{route.provider}:{route.model}"
        self._reserved[key] = self._reserved.get(key, 0) + reserved
        return reserved

    @staticmethod
    def _durable_budget_enabled() -> bool:
        return settings.app_env == "production" and bool(
            settings.model_gateway_budget_enabled
        )

    async def _admit(
        self,
        route: ModelRoute,
        estimated: int,
        kwargs: dict[str, Any],
        *,
        bounded: bool = False,
    ) -> tuple[int, Reservation | None]:
        self.require_enabled()
        if not self._durable_budget_enabled():
            return self._reserve(route, estimated, kwargs), None
        from jarvis.ai import budget

        # Bounded Ollama enforces the provider-side CPU/context/prediction cap.
        # Reserve its full maximum, not a potentially inaccurate tokenizer estimate.
        if route.provider == "ollama" and bounded:
            tokens = 2048 + kwargs["max_tokens"]
        elif route.provider == "local":
            tokens = max(1, estimated) + kwargs["max_tokens"]
        else:
            raise ProviderError("Provider lacks a verified production token bound")
        reservation = await budget.reserve(
            provider=route.provider,
            model=route.model,
            tokens=tokens,
            limit=settings.model_gateway_budget_limit,
            window_seconds=settings.model_gateway_budget_window_seconds,
        )
        return tokens, reservation

    async def _settle(
        self,
        route: ModelRoute,
        reserved: int,
        durable: Reservation | None,
        used: int,
        *,
        succeeded: bool,
    ) -> None:
        if durable is None:
            self._finish(route, reserved, used if succeeded else reserved)
            return
        # Precharge remains durable on crash, errors or cancellation.
        if succeeded:
            from jarvis.ai import budget

            if used > reserved:
                raise ProviderError("Provider exceeded its verified token bound")
            await budget.settle(durable, actual=max(used, 1))

    def _finish(self, route: ModelRoute, reservation: int, used: int) -> None:
        key = f"{route.provider}:{route.model}"
        self._reserved[key] -= reservation
        if not self._reserved[key]:
            del self._reserved[key]
        self._roll_window()
        self._record_usage(route.provider, route.model, used)

    def _record_usage(self, provider: str, model: str, tokens: int = 0) -> None:
        """Record usage for provider:model.

        Args:
            provider: Provider name.
            model: Model name.
            tokens: Token count to add.
        """
        key = f"{provider}:{model}"
        self._usage[key] = self._usage.get(key, 0) + max(tokens, 1)

    async def complete(
        self,
        *,
        task_type: str = "default",
        messages: list[dict[str, Any]],
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Complete a chat completion through the model gateway.

        All model access passes through this method. Provider credentials
        are never exposed to callers. Cloud fallback requires explicit
        configuration (disabled by default).

        Args:
            task_type: Task type for routing.
            messages: Chat messages.
            **kwargs: Additional completion parameters.

        Returns:
            The provider's completion response.

        Raises:
            ProviderError: If routing or completion fails.
        """
        route = self.route(task_type=task_type)
        adapter = self._providers.get(route.provider)
        if adapter is None:
            raise ProviderError(f"Provider not registered: {route.provider}")
        if (
            route.provider not in {"local", "ollama"}
            and not settings.cloud_fallback_enabled
        ):
            raise ProviderError("Cloud inference is disabled")

        # Trusted configuration controls admission, never an API caller's false override.
        bounded = route.provider == "ollama" and (
            settings.ollama_bounded_local or kwargs.get("bounded_local", False)
        )
        if bounded:
            kwargs["bounded_local"] = True
        assembled_messages, estimated_tokens = self._assemble(
            route, messages, kwargs, bounded=bounded
        )

        # Check budget before execution
        reservation, durable = await self._admit(
            route, estimated_tokens, kwargs, bounded=bounded
        )

        self.logger.info(
            "Model completion requested",
            extra={
                "provider": route.provider,
                "model": route.model,
                "task_type": task_type,
                "message_count": len(messages),
                "assembled_messages": len(assembled_messages),
                "estimated_tokens": estimated_tokens,
            },
        )

        used_tokens = reservation
        succeeded = False
        try:
            result = await adapter.complete(
                model=route.model, messages=assembled_messages, **kwargs
            )
            reported = result.get("usage", {}).get("total_tokens")
            if type(reported) is int and reported >= 0:
                used_tokens = reported
            succeeded = True
        except Exception:  # noqa: BLE001 - sanitize provider failures
            self.logger.error(
                "Provider completion failed",
                extra={
                    "provider": route.provider,
                    "model": route.model,
                },
            )
            raise ProviderError(f"Provider {route.provider} failed") from None

        finally:
            await self._settle(
                route, reservation, durable, used_tokens, succeeded=succeeded
            )

        return {
            **result,
            "provider": route.provider,
            "model": route.model,
            "task_type": task_type,
        }

    async def complete_stream(
        self,
        *,
        task_type: str = "default",
        messages: list[dict[str, Any]],
        **kwargs: Any,
    ) -> AsyncIterator[dict[str, Any]]:
        """Stream a chat completion through the model gateway.

        Args:
            task_type: Task type for routing.
            messages: Chat messages.
            **kwargs: Additional completion parameters.

        Yields:
            Chunks of the completion response.

        Raises:
            ProviderError: If routing or completion fails.
        """
        route = self.route(task_type=task_type)
        adapter = self._providers.get(route.provider)
        if adapter is None:
            raise ProviderError(f"Provider not registered: {route.provider}")
        if (
            route.provider not in {"local", "ollama"}
            and not settings.cloud_fallback_enabled
        ):
            raise ProviderError("Cloud inference is disabled")

        # Bounded local responses are admitted as a whole before emitting any
        # content. This uses the same budget checks and accounting as chat.
        if route.provider == "ollama" and (
            settings.ollama_bounded_local or kwargs.get("bounded_local", False)
        ):
            result = await self.complete(
                task_type=task_type, messages=messages, **kwargs
            )
            yield {
                "provider": result["provider"],
                "model": result["model"],
                "task_type": result["task_type"],
                "content": result["response"],
                "finish_reason": result["finish_reason"],
            }
            return

        self.logger.info(
            "Model streaming requested",
            extra={
                "provider": route.provider,
                "model": route.model,
                "task_type": task_type,
                "message_count": len(messages),
            },
        )

        assembled_messages, estimated_tokens = self._assemble(route, messages, kwargs)

        # Check budget before execution
        reservation, durable = await self._admit(route, estimated_tokens, kwargs)

        # Streams may omit usage or be cancelled; conservatively charge the reservation.
        used_tokens = reservation
        succeeded = False
        try:
            async for chunk in adapter.complete_stream(
                model=route.model, messages=assembled_messages, **kwargs
            ):
                reported = chunk.get("usage", {}).get("total_tokens")
                if type(reported) is int and reported >= 0:
                    used_tokens = reported
                yield {
                    **chunk,
                    "provider": route.provider,
                    "model": route.model,
                    "task_type": task_type,
                }
            succeeded = True
        except Exception:  # noqa: BLE001 - sanitize provider failures
            self.logger.error(
                "Provider streaming failed",
                extra={
                    "provider": route.provider,
                    "model": route.model,
                },
            )
            raise ProviderError(f"Provider {route.provider} failed") from None

        finally:
            await self._settle(
                route, reservation, durable, used_tokens, succeeded=succeeded
            )

    def usage(self) -> dict[str, int]:
        """Return usage accounting by provider:model."""
        self._roll_window()
        return dict(self._usage)

    async def current_usage_stats(self) -> dict[str, dict[str, Any]]:
        """Use durable current-window accounting when admission is durable."""
        if not self._durable_budget_enabled():
            return self.usage_stats()
        from jarvis.ai import budget

        result = {}
        usage = await budget.current_usage()
        total = sum(usage.values())
        for key, used in usage.items():
            detail = estimate_budget_usage(total, settings.model_gateway_budget_limit)
            detail["used"] = used
            detail["provider"], detail["model"] = key.split(":", 1)
            result[key] = detail
        return result

    def usage_stats(self) -> dict[str, dict[str, Any]]:
        """Return detailed usage accounting with budget information.

        Returns:
            Dict mapping provider:model to usage stats including budget info.
        """
        result: dict[str, dict[str, Any]] = {}
        for key, used in self.usage().items():
            result[key] = estimate_budget_usage(
                used, settings.model_gateway_budget_limit
            )
            result[key]["provider"] = key.split(":", 1)[0]
            result[key]["model"] = key.split(":", 1)[1] if ":" in key else ""
        return result


gateway = ModelGateway()

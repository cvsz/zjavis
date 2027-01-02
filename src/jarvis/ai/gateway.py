"""Model gateway: provider abstraction, model registry, and routing.

Per javis-blueprint.md section 4, all model access must pass through
this gateway. Application modules must not embed provider credentials
or APIs. Cloud fallback is disabled by default.
"""

from __future__ import annotations

import time
from collections.abc import AsyncIterator
from typing import Any

from jarvis.ai.context import assemble_context, estimate_budget_usage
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

        if settings.cloud_fallback_enabled:
            self.logger.warning(
                "Cloud model fallback is ENABLED. Private data may egress to external providers.",
            )
        else:
            self.logger.info(
                "Cloud model fallback disabled (default per blueprint §4.2)"
            )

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

    def route(self, *, task_type: str = "default") -> ModelRoute:
        """Select a model route for the given task type.

        Args:
            task_type: The type of task being routed.

        Returns:
            A :class:`ModelRoute` with provider, model, and capability.

        Raises:
            ProviderError: If no route exists for the task type.
        """
        route = self._routes.get(task_type) or self._routes.get("default")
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

        key = f"{provider}:{model}"
        self._roll_window()
        current_usage = self._usage.get(key, 0) + self._reserved.get(key, 0)
        budget = settings.model_gateway_budget_limit

        metrics = estimate_budget_usage(current_usage + estimated_tokens, budget)
        if metrics["exceeded"]:
            raise ProviderError(
                f"Budget exceeded for {provider}:{model}. "
                f"Used: {metrics['used']}, Limit: {metrics['limit']}"
            )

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
            kwargs.setdefault("max_tokens", 256)
        # Assemble context with token budget
        max_tokens = route.capability.max_context_tokens
        if bounded:
            max_tokens = min(max_tokens, 2048)
        assembled_messages = assemble_context(messages, max_tokens=max_tokens)

        # Estimate token count for budget check
        estimated_tokens = sum(
            len(str(m.get("content", ""))) // 4 for m in assembled_messages
        )

        # Check budget before execution
        reservation = self._reserve(route, estimated_tokens, kwargs)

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
        try:
            result = await adapter.complete(
                model=route.model, messages=assembled_messages, **kwargs
            )
            reported = result.get("usage", {}).get("total_tokens")
            if type(reported) is int and reported >= 0:
                used_tokens = reported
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
            self._finish(route, reservation, used_tokens)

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

        # Assemble context
        assembled_messages = assemble_context(
            messages, max_tokens=route.capability.max_context_tokens
        )

        # Estimate token count for budget check
        estimated_tokens = sum(
            len(str(m.get("content", ""))) // 4 for m in assembled_messages
        )

        # Check budget before execution
        reservation = self._reserve(route, estimated_tokens, kwargs)

        # Streams may omit usage or be cancelled; conservatively charge the reservation.
        used_tokens = reservation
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
            self._finish(route, reservation, used_tokens)

    def usage(self) -> dict[str, int]:
        """Return usage accounting by provider:model."""
        self._roll_window()
        return dict(self._usage)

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

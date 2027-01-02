"""Smart environment: IoT device provider abstraction.

Per JARVIS blueprint, smart environment capabilities are gated behind the
``smart_environment_enabled`` configuration flag. Providers follow the same
adapter pattern as the model gateway. No device credentials are embedded;
configuration comes from environment variables.
"""

from __future__ import annotations

import asyncio
import json
import ssl
from abc import ABC, abstractmethod
from typing import Any

from jarvis.core.config import settings
from jarvis.core.exceptions import ProviderError
from jarvis.core.logging import get_logger

logger = get_logger(__name__)


class SmartEnvironmentProvider(ABC):
    """Abstract base class for smart environment / IoT providers."""

    @abstractmethod
    async def list_devices(self) -> list[dict[str, Any]]:
        """List all available devices.

        Returns:
            List of device dicts with at least ``id`` and ``name`` keys.
        """

    @abstractmethod
    async def get_device_state(self, device_id: str) -> dict[str, Any]:
        """Get the current state of a device.

        Args:
            device_id: The device identifier.

        Returns:
            Dict with device state information.
        """

    @abstractmethod
    async def set_device_state(
        self, device_id: str, state: dict[str, Any]
    ) -> dict[str, Any]:
        """Set the state of a device.

        Args:
            device_id: The device identifier.
            state: Desired state key-value pairs.

        Returns:
            Dict with the resulting device state.
        """


class LocalSmartEnvironmentProvider(SmartEnvironmentProvider):
    """Local smart environment provider — placeholder implementation.

    Returns empty results, keeping the system functional without
    IoT hardware while the ``smart_environment_enabled`` flag is false.
    """

    async def list_devices(self) -> list[dict[str, Any]]:
        return []

    async def get_device_state(self, device_id: str) -> dict[str, Any]:
        return {
            "device_id": device_id,
            "state": "unknown",
            "provider": "local",
            "error": "local smart environment not implemented",
        }

    async def set_device_state(
        self, device_id: str, state: dict[str, Any]
    ) -> dict[str, Any]:
        return {
            "device_id": device_id,
            "state": state,
            "provider": "local",
            "error": "local smart environment not implemented",
        }


class MQTTSmartEnvironmentProvider(SmartEnvironmentProvider):
    """MQTT smart environment / IoT provider.

    Connects to an MQTT broker to discover devices, read device state, and
    set device state via MQTT topics. Device topics follow the convention:

    - ``{topic_prefix}/devices`` — discover available devices (retained message)
    - ``{topic_prefix}/devices/{device_id}/state`` — current device state
    - ``{topic_prefix}/devices/{device_id}/set`` — set device state command

    No credentials are embedded; configuration comes from environment
    variables.
    """

    def __init__(
        self,
        *,
        broker_host: str,
        broker_port: int = 1883,
        username: str | None = None,
        password: str | None = None,
        topic_prefix: str = "jarvis/smarthome",
        tls: bool = False,
        client_id: str = "jarvis-smarthome",
    ) -> None:
        self.broker_host = broker_host
        self.broker_port = broker_port
        self.username = username
        self.password = password
        self.topic_prefix = topic_prefix.rstrip("/")
        self.tls = tls
        self.client_id = client_id
        self._client = None
        self._connected = False
        self._devices: dict[str, dict[str, Any]] = {}
        self._device_states: dict[str, dict[str, Any]] = {}

    def _get_client(self):
        """Get or create the MQTT client instance."""
        try:
            import importlib

            mqtt = importlib.import_module("paho.mqtt.client")
        except ImportError:
            raise ProviderError(
                "paho-mqtt not installed. Install with: pip install paho-mqtt"
            )

        if self._client is None:
            client = mqtt.Client(client_id=self.client_id)
            if self.username:
                client.username_pw_set(self.username, self.password)
            if self.tls:
                client.tls_set(context=ssl.create_default_context())
            client.on_connect = self._on_connect
            client.on_message = self._on_message
            client.connect_async(self.broker_host, self.broker_port)
            client.loop_start()
            self._client = client
        return self._client

    def _on_connect(self, client, userdata, flags, rc):
        """MQTT connect callback."""
        if rc == 0:
            self._connected = True
            client.subscribe(f"{self.topic_prefix}/devices/+/state")
        else:
            self._connected = False

    def _on_message(self, client, userdata, msg):
        """MQTT message callback for state updates."""
        try:
            topic = msg.topic
            if topic.startswith(f"{self.topic_prefix}/devices/") and topic.endswith(
                "/state"
            ):
                device_id = topic.split("/")[-2]
                payload = json.loads(msg.payload.decode("utf-8"))
                self._device_states[device_id] = payload
            elif topic == f"{self.topic_prefix}/devices":
                payload = json.loads(msg.payload.decode("utf-8"))
                if isinstance(payload, list):
                    for device in payload:
                        if "id" in device:
                            self._devices[device["id"]] = device
                elif isinstance(payload, dict) and "id" in payload:
                    self._devices[payload["id"]] = payload
        except (json.JSONDecodeError, UnicodeDecodeError, IndexError):
            pass  # Ignore malformed messages

    async def list_devices(self) -> list[dict[str, Any]]:
        """List all available devices discovered via MQTT."""
        client = self._get_client()
        # Publish a discovery request and wait briefly for responses
        client.publish(f"{self.topic_prefix}/devices/discover", "")
        await asyncio.sleep(0.5)
        return list(self._devices.values())

    async def get_device_state(self, device_id: str) -> dict[str, Any]:
        """Get the current state of a device via MQTT."""
        client = self._get_client()
        # Request current state
        client.publish(f"{self.topic_prefix}/devices/{device_id}/state/get", "")
        await asyncio.sleep(0.5)
        return {
            "device_id": device_id,
            "state": self._device_states.get(device_id, {}),
            "provider": "mqtt",
            "connected": self._connected,
        }

    async def set_device_state(
        self, device_id: str, state: dict[str, Any]
    ) -> dict[str, Any]:
        """Set the state of a device via MQTT."""
        client = self._get_client()
        client.publish(
            f"{self.topic_prefix}/devices/{device_id}/set",
            json.dumps(state),
        )
        await asyncio.sleep(0.5)
        return {
            "device_id": device_id,
            "state": state,
            "provider": "mqtt",
        }


class SmartEnvironmentService:
    """High-level smart environment service that delegates to a provider.

    Raises :class:`RuntimeError` if smart environment is not enabled in
    configuration.
    """

    def __init__(
        self,
        *,
        provider: SmartEnvironmentProvider | None = None,
        enabled: bool = False,
    ) -> None:
        self.provider = provider or LocalSmartEnvironmentProvider()
        self.enabled = enabled

    def require_enabled(self) -> None:
        if not self.enabled:
            raise RuntimeError(
                "Smart environment is disabled. "
                "Set JARVIS_SMART_ENVIRONMENT_ENABLED=true to enable."
            )
        if (
            settings.app_env != "development"
            and type(self.provider) is not LocalSmartEnvironmentProvider
        ):
            raise RuntimeError(
                "External smart environment provider is not qualified for deployment"
            )

    async def list_devices(self) -> list[dict[str, Any]]:
        self.require_enabled()
        return await self.provider.list_devices()

    async def get_device_state(self, device_id: str) -> dict[str, Any]:
        self.require_enabled()
        return await self.provider.get_device_state(device_id)

    async def set_device_state(
        self, device_id: str, state: dict[str, Any]
    ) -> dict[str, Any]:
        self.require_enabled()
        return await self.provider.set_device_state(device_id, state)


def _build_provider() -> SmartEnvironmentProvider:
    """Select and build the smart environment provider from configuration.

    Supports ``local`` (stub) and ``mqtt`` providers. The provider name is
    read from ``JARVIS_SMART_ENV_PROVIDER`` (default ``local``). MQTT
    connection details come from ``JARVIS_SMART_ENV_BROKER_HOST``,
    ``JARVIS_SMART_ENV_BROKER_PORT``, ``JARVIS_SMART_ENV_BROKER_USER``,
    ``JARVIS_SMART_ENV_BROKER_PASS``, ``JARVIS_SMART_ENV_TOPIC_PREFIX``,
    and ``JARVIS_SMART_ENV_TLS``.
    """
    provider_name = settings.smart_environment_provider or "local"

    if provider_name == "mqtt":
        return MQTTSmartEnvironmentProvider(
            broker_host=settings.smart_env_broker_host or "localhost",
            broker_port=settings.smart_env_broker_port or 1883,
            username=settings.smart_env_broker_user,
            password=settings.smart_env_broker_pass,
            topic_prefix=settings.smart_env_topic_prefix or "jarvis/smarthome",
            tls=settings.smart_env_tls,
        )
    if provider_name == "local":
        return LocalSmartEnvironmentProvider()
    logger.warning(
        "Unknown smart environment provider '%s', falling back to local stub",
        provider_name,
    )
    return LocalSmartEnvironmentProvider()


smart_environment = SmartEnvironmentService(
    provider=_build_provider(),
    enabled=settings.smart_environment_enabled,
)

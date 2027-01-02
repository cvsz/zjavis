"""Unqualified media providers must not receive request data in deployment."""

from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from jarvis.ai import vision as vision_impl
from jarvis.ai import voice as voice_impl
from jarvis.api import vision as vision_api
from jarvis.api import voice as voice_api
from jarvis.core.config import settings


@pytest.mark.asyncio
@pytest.mark.parametrize("provider_name", ["azure", "google", "aws", "nvidia"])
@pytest.mark.parametrize("operation", ["stt", "tts"])
async def test_deployed_external_voice_never_calls_provider(
    monkeypatch, provider_name, operation
):
    monkeypatch.setattr(settings, "app_env", "production")
    monkeypatch.setattr(settings, "voice_enabled", True)
    provider = voice_impl._build_provider(
        stt_provider=provider_name,
        stt_api_key="fixture",
        stt_api_url=None,
        tts_provider=provider_name,
        tts_api_key="fixture",
        tts_api_url=None,
    )
    monkeypatch.setattr(provider, "speech_to_text", AsyncMock())
    monkeypatch.setattr(provider, "text_to_speech", AsyncMock())
    service = voice_impl.VoiceService(provider=provider, enabled=True)
    with pytest.raises(RuntimeError, match="not qualified"):
        if operation == "stt":
            await service.speech_to_text(audio_bytes=b"fixture")
        else:
            await service.text_to_speech(text="fixture")
    monkeypatch.setattr(voice_api, "voice", service)
    monkeypatch.setattr(voice_api, "get_current_user", AsyncMock())
    with pytest.raises(HTTPException) as error:
        if operation == "stt":
            await voice_api.speech_to_text(
                voice_api.SpeechToTextRequest(audio_b64="!invalid!"),
                session=AsyncMock(),
                authorization="Bearer fixture",
            )
        else:
            await voice_api.text_to_speech(
                voice_api.TextToSpeechRequest(text="fixture"),
                session=AsyncMock(),
                authorization="Bearer fixture",
            )
    assert error.value.status_code == 503
    provider.speech_to_text.assert_not_awaited()
    provider.text_to_speech.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("provider_name", ["openai", "nvidia"])
@pytest.mark.parametrize("operation", ["describe", "analyze"])
async def test_deployed_external_vision_never_calls_provider(
    monkeypatch, provider_name, operation
):
    monkeypatch.setattr(settings, "app_env", "production")
    monkeypatch.setattr(settings, "vision_enabled", True)
    provider = vision_impl._build_provider(
        provider=provider_name,
        api_key="fixture",
        api_url=None,
        model=None,
    )
    monkeypatch.setattr(provider, "describe_image", AsyncMock())
    monkeypatch.setattr(provider, "analyze_image", AsyncMock())
    service = vision_impl.VisionService(provider=provider, enabled=True)
    with pytest.raises(RuntimeError, match="not qualified"):
        if operation == "describe":
            await service.describe_image(image_bytes=b"\x89PNG\r\n\x1a\nfixture")
        else:
            await service.analyze_image(
                image_bytes=b"\x89PNG\r\n\x1a\nfixture", questions=["fixture"]
            )
    monkeypatch.setattr(vision_api, "vision", service)
    monkeypatch.setattr(vision_api, "get_current_user", AsyncMock())
    with pytest.raises(HTTPException) as error:
        if operation == "describe":
            await vision_api.describe_image(
                vision_api.DescribeImageRequest(image_b64="!invalid!"),
                session=AsyncMock(),
                authorization="Bearer fixture",
            )
        else:
            await vision_api.analyze_image(
                vision_api.AnalyzeImageRequest(
                    image_b64="!invalid!", questions=["fixture"]
                ),
                session=AsyncMock(),
                authorization="Bearer fixture",
            )
    assert error.value.status_code == 503
    provider.describe_image.assert_not_awaited()
    provider.analyze_image.assert_not_awaited()


@pytest.mark.asyncio
async def test_staging_external_blocked_but_development_provider_remains_usable(
    monkeypatch,
):
    provider = voice_impl._build_provider(
        stt_provider="azure",
        stt_api_key="fixture",
        stt_api_url=None,
        tts_provider="azure",
        tts_api_key="fixture",
        tts_api_url=None,
    )
    callback = AsyncMock(return_value={"text": "fixture"})
    monkeypatch.setattr(provider, "speech_to_text", callback)
    service = voice_impl.VoiceService(provider=provider, enabled=True)
    monkeypatch.setattr(settings, "app_env", "staging")
    with pytest.raises(RuntimeError, match="not qualified"):
        await service.speech_to_text(audio_bytes=b"fixture")
    callback.assert_not_awaited()
    monkeypatch.setattr(settings, "app_env", "development")
    assert await service.speech_to_text(audio_bytes=b"fixture") == {"text": "fixture"}
    callback.assert_awaited_once()


@pytest.mark.asyncio
async def test_production_local_media_stubs_preserve_existing_behavior(monkeypatch):
    monkeypatch.setattr(settings, "app_env", "production")
    voice = voice_impl.VoiceService(enabled=True)
    vision = vision_impl.VisionService(enabled=True)
    assert (await voice.speech_to_text(audio_bytes=b"fixture"))["provider"] == "local"
    assert (await vision.describe_image(image_bytes=b"\x89PNG\r\n\x1a\nfixture"))[
        "provider"
    ] == "local"

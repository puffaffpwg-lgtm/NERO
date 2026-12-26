"""Explicit ElevenLabs-compatible and OpenAI Speech adapters, binary MP3 only."""
import re
import time

from nero_backend.voice_usage import attempt, header, scope

import httpx
from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse
from pydantic import Field

from nero_backend.ai_adapters import AdapterError, _check, destination_guard, normalize_base_url, pinned_destination
from nero_backend.ai_registry import Strict, require_owner

router = APIRouter()


class SpeechAdapter:
    def __init__(self, protocol, base_url, *, client_factory=None, guard=destination_guard):
        if protocol not in {"resellapi_jobs", "elevenlabs_tts", "openai_speech"}:
            raise AdapterError("unsupported")
        self.protocol, self.base_url = protocol, normalize_base_url(base_url)
        if protocol == "resellapi_jobs" and self.base_url != "https://resellapi.top/v1":
            raise AdapterError("unsupported")
        self.client_factory = client_factory or (lambda: httpx.Client(timeout=httpx.Timeout(120, connect=10), follow_redirects=False, trust_env=False))
        self.guard = guard

    def synthesize(self, key, text, model, voice):
        if not text.strip() or len(text) > 600:
            raise AdapterError("invalid_text")
        if not voice or len(voice) > 200 or len(model) > 200:
            raise AdapterError("voice_required")
        if self.protocol == "resellapi_jobs":
            from nero_backend import resellapi
            if not model or len(model) > 80 or len(voice) > 80:
                raise AdapterError("voice_and_model_required")
            status, audio = resellapi.synthesize(resellapi.SpeechRequest(text=text, model_id=model, voice_id=voice), api_key=key)
            if status != "ok":
                raise AdapterError(status)
            return audio
        destination, host_headers, extensions = pinned_destination(self.base_url, self.guard)
        if self.protocol == "elevenlabs_tts":
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,200}", voice):
                raise AdapterError("invalid_voice")
            url = destination + "/text-to-speech/" + voice
            body = {"text": text}
            if model:
                body["model_id"] = model  # Optional: retain provider default if absent.
            headers = {"xi-api-key": key} if key else {}
        else:
            if not model:
                raise AdapterError("model_required")
            url = destination + "/audio/speech"
            body = {"model": model, "voice": voice, "input": text, "response_format": "mp3"}
            headers = {"Authorization": f"Bearer {key}"} if key else {}
        headers["Accept"] = "audio/mpeg"
        headers.update(host_headers)
        try:
            with self.client_factory() as client:
                with attempt(self.protocol, text, model) as usage, client.stream("POST", url, json=body, headers=headers, extensions=extensions, follow_redirects=False) as response:
                    header(usage, response, self.protocol == "elevenlabs_tts" and self.base_url == "https://api.elevenlabs.io/v1")
                    _check(response)
                    if response.headers.get("content-type", "").split(";")[0] not in {"audio/mpeg", "audio/mp3", "application/octet-stream"}:
                        raise AdapterError("invalid_audio")
                    audio = bytearray()
                    deadline = time.monotonic() + 120
                    for chunk in response.iter_bytes():
                        if time.monotonic() > deadline:
                            raise AdapterError("timeout")
                        audio.extend(chunk)
                        if len(audio) > 4 * 1024 * 1024:
                            raise AdapterError("audio_too_large")
                    if len(audio) < 100 or not (audio[:3] == b"ID3" or audio[0] == 255 and audio[1] & 224 == 224):
                        raise AdapterError("invalid_audio")
                    usage["completed"] = True
                    return bytes(audio)
        except httpx.TimeoutException:
            raise AdapterError("timeout") from None
        except httpx.HTTPError:
            raise AdapterError("network_error") from None


def configured_speech(registry, text, expected_provider=None, route_token=None):
    from nero_backend.voice_usage import active
    resolved = registry.resolve("speech")
    context = active.get()
    with scope(registry.voice_usage, resolved[0]["id"] if resolved else None, context[2] if context else "desktop"):
        return _configured_speech(registry, text, expected_provider, route_token, resolved)


def _configured_speech(registry, text, expected_provider, route_token, resolved):
    from nero_backend import elevenlabs, resellapi
    if resolved is None:
        raise AdapterError("legacy_route")
    row, route = resolved
    if expected_provider is not None and (expected_provider != row["id"] or route_token != f"{row['revision']}_{route['route_version']}"):
        raise AdapterError("configuration_changed")
    registry.network(row)
    if row["legacy"] == "qwen":
        raise AdapterError("local_qwen_desktop_only")
    if row["legacy"] in {"elevenlabs", "resellapi"}:
        module = elevenlabs if row["legacy"] == "elevenlabs" else resellapi
        status, audio = module.synthesize(module.SpeechRequest(text=text, voice_id=route["voice_id"], model_id=route["model_id"]))
        if status != "ok":
            raise AdapterError(status)
        return audio
    import json
    config = json.loads(row["config"])
    if not config.get("tts_protocol"):
        raise AdapterError("unsupported")
    return registry.tts_factory(config["tts_protocol"], config["base_url"]).synthesize(registry.key(row), text, route["model_id"], route["voice_id"])


class SpeechRequest(Strict):
    text: str = Field(min_length=1, max_length=600)
    expected_provider: str | None = Field(default=None, max_length=50)
    route_token: str | None = Field(default=None, max_length=80)


@router.post("/internal/ai/speech")
def speech(payload: SpeechRequest, request: Request):
    require_owner(request)
    try:
        audio = configured_speech(request.app.state.ai_registry, payload.text, payload.expected_provider, payload.route_token)
        return Response(audio, media_type="audio/mpeg", headers={"Cache-Control": "no-store"})
    except AdapterError as exc:
        return JSONResponse({"status": exc.code}, status_code=400, headers={"Cache-Control": "no-store"})

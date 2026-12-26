"""Explicit opt-in ElevenLabs TTS; fixed HTTPS destination, no fallback."""
import json
import re

import httpx
from nero_backend.voice_usage import attempt, header
from fastapi import APIRouter
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field

from nero_backend.provider import read_key

router = APIRouter()
URL = "https://api.elevenlabs.io/v1/text-to-speech"
OUTPUT_FORMAT = "mp3_44100_128"
MAX_ERROR_BYTES = 8192


def provider_failure(response: httpx.Response) -> str:
    """Return only known diagnostic codes; never forward provider text or secrets."""
    body = bytearray()
    for chunk in response.iter_bytes():
        if len(body) + len(chunk) > MAX_ERROR_BYTES:
            break
        body.extend(chunk)
    try:
        detail = json.loads(body).get("detail", {})
    except (ValueError, UnicodeError, AttributeError):
        detail = {}
    if not isinstance(detail, dict):
        detail = {}
    code = detail.get("code") or detail.get("status")
    param = detail.get("param")
    if not isinstance(code, str):
        code = ""
    if not isinstance(param, str):
        param = ""
    if code in {"voice_not_found", "invalid_voice_id"}:
        return "voice_unavailable"
    if code in {"model_not_found", "unsupported_model"}:
        return "model_unavailable"
    if code in {"quota_exceeded", "insufficient_credits"}:
        return "quota_exceeded"
    if code in {"invalid_api_key", "missing_api_key"}:
        return "invalid_key"
    if code in {"voice_access_denied", "model_access_denied"}:
        return "access_denied"
    if code in {"invalid_output_format"} or param == "output_format":
        return "output_format_unavailable"
    if code == "invalid_parameters" and param in {"model_id", "voice_id"}:
        return "model_unavailable" if param == "model_id" else "voice_unavailable"
    if code in {"max_character_limit_exceeded", "text_too_long", "invalid_text", "empty_text"}:
        return "text_rejected"
    return {
        400: "request_rejected",
        401: "invalid_key", 402: "quota_exceeded", 403: "access_denied",
        404: "voice_unavailable", 422: "request_rejected",
        429: "rate_limited", 500: "provider_unavailable", 503: "provider_unavailable",
        301: "redirect_blocked", 302: "redirect_blocked",
        303: "redirect_blocked", 307: "redirect_blocked", 308: "redirect_blocked",
    }.get(response.status_code, "provider_error")


class SpeechRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=600)
    voice_id: str = Field(min_length=1, max_length=80)
    model_id: str = Field(min_length=1, max_length=80)


def synthesize(payload: SpeechRequest) -> tuple[str, bytes]:
    if (not re.fullmatch(r"[A-Za-z0-9]{1,80}", payload.voice_id)
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", payload.model_id)):
        return "invalid_settings", b""
    try:
        key = read_key("elevenlabs")
    except (RuntimeError, OSError, AttributeError, UnicodeError):
        return "key_unavailable", b""
    try:
        with httpx.Client(timeout=60, follow_redirects=False, trust_env=False) as client:
            with attempt("elevenlabs_tts", payload.text, payload.model_id) as usage, client.stream(
                "POST", f"{URL}/{payload.voice_id}",
                params={"output_format": OUTPUT_FORMAT},
                headers={"xi-api-key": key, "Accept": "audio/mpeg"},
                json={"text": payload.text, "model_id": payload.model_id},
            ) as response:
                header(usage, response)
                if response.status_code != 200:
                    return provider_failure(response), b""
                if not response.headers.get("content-type", "").lower().startswith("audio/"):
                    return "provider_error", b""
                audio = bytearray()
                for chunk in response.iter_bytes():
                    if len(audio) + len(chunk) > 4 * 1024 * 1024:
                        return "provider_error", b""
                    audio.extend(chunk)
                if len(audio) < 100:
                    return "provider_error", b""
                usage["completed"] = True
                return "ok", bytes(audio)
    except (httpx.HTTPError, ValueError):
        return "network_or_protocol_error", b""
    finally:
        del key


@router.post("/internal/elevenlabs/speech")
def speech(payload: SpeechRequest):
    status, audio = synthesize(payload)
    if status == "ok":
        return Response(audio, media_type="audio/mpeg",
                        headers={"Cache-Control": "no-store"})
    return JSONResponse({"status": status}, status_code=400,
                        headers={"Cache-Control": "no-store"})

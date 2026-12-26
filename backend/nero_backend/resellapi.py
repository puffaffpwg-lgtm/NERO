"""ResellAPI ElevenLabs TTS jobs. Fixed origin; never follow redirects or forward keys."""
import json
import re
import time
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
from nero_backend.voice_usage import attempt
from fastapi import APIRouter
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field

from nero_backend.provider import read_key

router = APIRouter()
ORIGIN = "https://resellapi.top"
JOBS = f"{ORIGIN}/v1/voices/jobs"
MAX_AUDIO = 4 * 1024 * 1024
MAX_JSON = 65536
POLL_SECONDS = 2
DEADLINE_SECONDS = 120


class SpeechRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=600)
    voice_id: str = Field(min_length=1, max_length=80)
    model_id: str = Field(min_length=1, max_length=80)


def _error(response: httpx.Response) -> str:
    return {
        400: "invalid_settings", 401: "invalid_key", 402: "quota_exceeded",
        403: "access_denied", 404: "voice_unavailable",
        409: "job_conflict", 429: "rate_limited",
        500: "provider_unavailable", 502: "provider_unavailable",
        503: "provider_unavailable",
    }.get(response.status_code, "redirect_blocked" if 300 <= response.status_code < 400 else "provider_error")


def _json(response: httpx.Response) -> dict | None:
    body = bytearray()
    for chunk in response.iter_bytes():
        if len(body) + len(chunk) > MAX_JSON:
            return None
        body.extend(chunk)
    try:
        value = json.loads(body)
    except (ValueError, UnicodeError):
        return None
    return value if isinstance(value, dict) else None


def _audio_url(job_id: str, value: object) -> str | None:
    # Never send Authorization to a URL controlled by a job result on another host.
    fallback = f"/v1/voices/jobs/{job_id}/files/0?download=1"
    if not isinstance(value, str) or not value:
        value = fallback
    parts = urlsplit(value)
    if parts.scheme or parts.netloc:
        if parts.scheme != "https" or parts.netloc != "resellapi.top":
            return None
    if parts.fragment or not re.fullmatch(
        rf"/v1/voices/jobs/{re.escape(job_id)}/files/(?:[0-9]+|combined)", parts.path
    ):
        return None
    if parts.query and parts.query != "download=1":
        return None
    return f"{ORIGIN}{parts.path}" + (f"?{parts.query}" if parts.query else "")


def synthesize(payload: SpeechRequest, *, api_key: str | None = None) -> tuple[str, bytes]:
    if (not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", payload.voice_id)
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", payload.model_id)):
        return "invalid_settings", b""
    try:
        key = read_key("resellapi") if api_key is None else api_key
    except (RuntimeError, OSError, AttributeError, UnicodeError):
        return "key_unavailable", b""
    if not key.startswith("resell_api_"):
        return "invalid_key", b""
    headers = {"Authorization": f"Bearer {key}"}
    body = {
        "tool": "tts", "provider": "elevenlabs",
        "voiceId": payload.voice_id, "modelId": payload.model_id,
        "language": "ru", "text": payload.text,
    }
    # One unique key per synthesis. Do not resubmit on ambiguity or 409:
    # the job may already have been created and charged.
    job_key = f"nero-voice-{uuid4().hex}"
    try:
        with httpx.Client(timeout=20, follow_redirects=False, trust_env=False) as client, attempt("resellapi_jobs", payload.text, payload.model_id) as usage:
            with client.stream("POST", JOBS, headers={**headers, "Idempotency-Key": job_key}, json=body) as created:
                if created.status_code not in (200, 201, 202):
                    return _error(created), b""
                data = _json(created)
            job_id = data.get("id") if data else None
            if not isinstance(job_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", job_id):
                return "provider_error", b""

            deadline = time.monotonic() + DEADLINE_SECONDS
            while True:
                if time.monotonic() >= deadline:
                    return "job_timeout", b""
                with client.stream("GET", f"{JOBS}/{job_id}", headers=headers) as status:
                    if status.status_code != 200:
                        return _error(status), b""
                    data = _json(status)
                if data is None:
                    return "provider_error", b""
                state = data.get("state")
                if state == "completed":
                    result = data.get("result")
                    path = result.get("audio") if isinstance(result, dict) else None
                    url = _audio_url(job_id, path)
                    if url is None:
                        return "unsafe_audio_url", b""
                    with client.stream("GET", url, headers=headers) as audio_response:
                        if audio_response.status_code != 200:
                            return _error(audio_response), b""
                        audio = bytearray()
                        for chunk in audio_response.iter_bytes():
                            if len(audio) + len(chunk) > MAX_AUDIO:
                                return "audio_too_large", b""
                            audio.extend(chunk)
                        if len(audio) < 100 or not (
                            audio.startswith(b"ID3") or
                            (audio[0] == 0xff and audio[1] & 0xe0 == 0xe0)
                        ):
                            return "invalid_audio", b""
                        usage["completed"] = True
                        return "ok", bytes(audio)
                if state == "failed":
                    return "job_failed", b""
                if state not in {"pending", "queued", "running", "processing", "in_progress", "partial", "review"}:
                    return "provider_error", b""
                time.sleep(POLL_SECONDS)
    except (httpx.HTTPError, ValueError):
        return "network_error", b""
    finally:
        del key


@router.post("/internal/resellapi/speech")
def speech(payload: SpeechRequest):
    status, audio = synthesize(payload)
    if status == "ok":
        return Response(audio, media_type="audio/mpeg", headers={"Cache-Control": "no-store"})
    return JSONResponse({"status": status}, status_code=400, headers={"Cache-Control": "no-store"})

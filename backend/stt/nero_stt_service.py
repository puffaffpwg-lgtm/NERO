"""Private, local-only speech-to-text child for NERO Desktop."""
from __future__ import annotations

import base64
import binascii
from contextlib import redirect_stdout
import io
import json
import secrets
import socket
import sys
import threading
import time
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
import uvicorn

if getattr(sys, "frozen", False):
    import os
    MODEL_DIR = Path(os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA") or str(Path.home())) / "NERO" / "models" / "faster-whisper-small"
else:
    MODEL_DIR = Path(__file__).resolve().parent / "models" / "faster-whisper-small"
MAX_AUDIO_BYTES = 2 * 1024 * 1024
MAX_DURATION_SECONDS = 35
model = None
model_lock = threading.Lock()
parallel = "--discord-parallel" in sys.argv
inference_slots = threading.Semaphore(2 if parallel else 1)
token = ""


class AudioRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    audio: str = Field(min_length=100, max_length=2_800_000)
    language: str = Field(default="ru", pattern=r"^(ru|auto)$")


def ms_since(start: float) -> float:
    return round((time.perf_counter() - start) * 1000, 1)


def load_model_locked() -> float:
    global model
    if model is not None:
        return 0
    if not (MODEL_DIR / "model.bin").is_file():
        raise FileNotFoundError
    from faster_whisper import WhisperModel
    started = time.perf_counter()
    model = WhisperModel(str(MODEL_DIR), device="cpu", compute_type="int8",
                         cpu_threads=3 if parallel else 6, num_workers=2 if parallel else 1,
                         local_files_only=True)
    return ms_since(started)


def recognize(audio: bytes, language: str = "ru") -> dict:
    """Decode in memory; model loads only from the downloaded local directory."""
    if not 100 <= len(audio) <= MAX_AUDIO_BYTES:
        return {"status": "invalid_audio"}
    from faster_whisper.audio import decode_audio
    import numpy as np
    import webrtcvad
    started = time.perf_counter()
    try:
        samples = decode_audio(io.BytesIO(audio), sampling_rate=16000)
    except Exception:
        return {"status": "invalid_audio", "reason": "decode_failed", "decode_ms": ms_since(started)}
    seconds = len(samples) / 16000
    stats = {"decode_ms": ms_since(started), "duration_ms": round(seconds * 1000)}
    if seconds < 0.2 or seconds > MAX_DURATION_SECONDS:
        return {"status": "invalid_duration", "reason": "outside_0.2_35s",
                **stats}
    started = time.perf_counter()
    rms = float(np.sqrt(np.mean(samples * samples)))
    stats["rms"] = round(rms, 6)
    if rms < 0.002:
        return {"status": "no_speech", "reason": "rms_below_threshold",
                "vad_ms": ms_since(started), **stats}
    # WebRTC VAD rejects silence/noise before invoking Whisper. It is NOT a
    # wake-word model; the recognized text is checked separately for "Неро".
    pcm = (np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes()
    vad = webrtcvad.Vad(2)
    frames = [pcm[index:index + 640] for index in range(0, len(pcm) - 639, 640)]
    voiced = sum(vad.is_speech(frame, 16000) for frame in frames)
    stats.update(vad_ms=ms_since(started), vad_frames=len(frames), vad_voiced=voiced)
    if not frames or voiced < 3:
        return {"status": "no_speech", "reason": "stt_vad_below_3_frames",
                **stats}
    started = time.perf_counter()
    with inference_slots:
        stats["lock_wait_ms"] = ms_since(started)
        try:
            with model_lock:
                stats["model_load_ms"] = load_model_locked()
        except FileNotFoundError:
            return {"status": "model_missing", "reason": "model_file_missing", **stats}
        started = time.perf_counter()
        segments, _ = model.transcribe(samples,
                                       language=None if language == "auto" else "ru",
                                       beam_size=3, condition_on_previous_text=False,
                                       vad_filter=False)
        text = " ".join(segment.text.strip() for segment in segments).strip()
        stats["inference_ms"] = ms_since(started)
    if not text:
        return {"status": "no_speech", "reason": "whisper_no_segments",
                "elapsed_seconds": round(stats["inference_ms"] / 1000, 2), **stats}
    return {"status": "ok", "text": text[:8000],
            "elapsed_seconds": round(stats["inference_ms"] / 1000, 2), **stats}


def create_app() -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, redirect_slashes=False)

    @app.middleware("http")
    async def boundary(request: Request, call_next):
        if "origin" in request.headers:
            return JSONResponse(status_code=403, content={"status": "forbidden"})
        if not secrets.compare_digest(request.headers.get("authorization", ""),
                                      f"Bearer {token}"):
            return JSONResponse(status_code=401, content={"status": "unauthorized"})
        try:
            length = int(request.headers.get("content-length", "0"))
        except ValueError:
            return JSONResponse(status_code=400, content={"status": "invalid_length"})
        if length > 2_900_000:
            return JSONResponse(status_code=413, content={"status": "audio_too_large"})
        started = time.perf_counter()
        response = await call_next(request)
        response.headers["X-Nero-STT-Ms"] = str(ms_since(started))
        return response

    @app.get("/status")
    def status():
        return {"status": "ready", "model_loaded": model is not None, "local_only": True}

    @app.post("/preload")
    def preload():
        try:
            with model_lock:
                return {"status": "ready", "model_load_ms": load_model_locked()}
        except FileNotFoundError:
            return {"status": "model_missing"}
        except Exception:
            return {"status": "preload_failed"}

    @app.post("/transcribe")
    def transcribe(payload: AudioRequest):
        try:
            raw = base64.b64decode(payload.audio, validate=True)
        except (binascii.Error, ValueError):
            return {"status": "invalid_audio"}
        try:
            return recognize(raw, payload.language)
        except Exception:
            return {"status": "transcription_failed"}

    return app


def main() -> int:
    global token
    if sys.version_info[:2] != (3, 12):
        return 2
    # Import native runtime before Uvicorn starts. Avoid printing before bootstrap.
    with redirect_stdout(sys.stderr):
        import faster_whisper  # noqa: F401
    token = secrets.token_hex(32)
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    sock.listen(16)
    server = uvicorn.Server(uvicorn.Config(
        create_app(), log_level="warning", access_log=False, server_header=False,
        proxy_headers=False, timeout_graceful_shutdown=3))

    def parent_channel():
        sys.stdin.buffer.readline()
        server.should_exit = True

    threading.Thread(target=parent_channel, daemon=True).start()
    print(json.dumps({"port": sock.getsockname()[1], "token": token}), flush=True)
    try:
        server.run(sockets=[sock])
    finally:
        sock.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

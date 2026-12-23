"""Локальный TTS-сервис NERO на Qwen3-TTS (VoiceDesign 1.7B).

Отдельный процесс на backend/tts/.venv: torch+CUDA не должны попадать в
основной backend/.venv. Loopback only, Bearer-токен от Rust, браузерным
Origin отказ. Облачного TTS нет и fallback в облако отсутствует: если модель
не загрузилась, сервис возвращает ошибку, а не подменяет её синтезом речи
стороннего вендора.

Аудио не сохраняется на диск: WAV собирается в памяти и отдаётся байтами.
"""

from __future__ import annotations

import io
from contextlib import redirect_stdout
import json
import os
import socket
import re
import secrets
import sys
import threading
import time
from typing import Any, Literal

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field

MODEL_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "models",
                         "Qwen3-TTS-12Hz-1.7B-VoiceDesign")

# Лимит модели из официального README: не больше 600 символов за один вызов.
MAX_TEXT_CHARS = 600
MAX_INPUT_CHARS = 24000
# Замер на RTX 3070 Ti: ~2.3 с фиксированных на фразу + ~2.3 с на секунду
# звука. Много мелких фраз суммарно медленнее, поэтому держим фразы средними.
PHRASE_TARGET_CHARS = 220

VOICE_PRESETS: dict[str, str] = {
    "nero": (
        "Молодой женский голос, восемнадцать-двадцать лет, тёплый приятный тембр. "
        "Живая разговорная речь как в голосовом звонке: мягкие интонации с "
        "подъёмом на вопросах, короткие естественные паузы между мыслями, "
        "легкая полуулыбка в голосе. Не читает как диктор новостей."
    ),
    "nero_playful": (
        "Молодой дерзкий женский голос, восемнадцать-двадцать лет, чуть хрипотцы, "
        "игривая ленивая интонация. Быстрая разговорная речь с растянутыми "
        "гласными и саркастичными подъёмами, живые паузы перед колкостью."
    ),
    "nero_calm": (
        "Молодой спокойный женский голос, мягкий нежный тёплый тембр. Размеренная "
        "речь чуть медленнее обычного, плавные интонации, длинные мягкие паузы."
    ),
}
DEFAULT_VOICE = "nero"

state: dict[str, Any] = {
    "phase": "starting",       # starting | loading | ready | failed | disabled
    "error": "",
    "load_seconds": 0.0,
    "model": None,
    "synth_count": 0,
    "total_synth_seconds": 0.0,
    "total_audio_seconds": 0.0,
    "sample_rate": 0,
}
load_lock = threading.Lock()
synth_lock = threading.Lock()

# Позволяет бросить устаревшую очередь синтеза, когда пришёл новый ответ.
generation_lock = threading.Lock()
generation = 0


class SynthesizeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=MAX_TEXT_CHARS)
    voice: str = Field(default=DEFAULT_VOICE, max_length=40)
    language: Literal["Auto", "Russian", "English"] = "Auto"
    instruct: str = Field(default="", max_length=600)
    generation: int = Field(default=0, ge=0)


class SplitRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=MAX_INPUT_CHARS)


class GenerationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    generation: int = Field(ge=0)


def clean_text(text: str) -> str:
    """Убирает оформление, которое модель прочитала бы вслух."""
    text = re.sub(r"```.*?```", " ", text, flags=re.S)
    text = re.sub(r"`([^`]*)`", r"\1", text)
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"[*_#>|~]{1,}", " ", text)
    # Эмодзи и пиктограммы: TTS спотыкается о них и строит странные паузы.
    text = re.sub(r"[\U0001F000-\U0001FAFF\u2190-\u2BFF\uFE0F\u200D\u2700-\u27BF]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def split_sentences(text: str) -> list[str]:
    """Режет ответ на законченные фразы по границам предложений.

    Длинный ответ всё равно не влезает в 600 символов модели, а один большой
    блок заставил бы слушателя ждать весь синтез до первого звука. Фраза —
    минимальная единица, внутри которой модель сама строит интонацию и паузы,
    поэтому режем по предложениям, а не по символам или токенам.
    """
    cleaned = clean_text(text)
    if not cleaned:
        return []
    parts = [p.strip() for p in re.split(r"(?<=[.!?…])\s+", cleaned) if p.strip()]
    if not parts:
        parts = [cleaned]

    chunks: list[str] = []
    buffer = ""
    for part in parts:
        if len(part) > MAX_TEXT_CHARS:
            if buffer:
                chunks.append(buffer)
                buffer = ""
            chunks.extend(_hard_split(part))
            continue
        candidate = f"{buffer} {part}" if buffer else part
        if len(candidate) <= PHRASE_TARGET_CHARS:
            buffer = candidate
        else:
            if buffer:
                chunks.append(buffer)
            buffer = part
    if buffer:
        chunks.append(buffer)
    return [c for c in chunks if c]


def _hard_split(sentence: str) -> list[str]:
    pieces: list[str] = []
    current = ""
    for clause in re.split(r"(?<=[,;:—-])\s*", sentence):
        clause = clause.strip()
        if not clause:
            continue
        while len(clause) > MAX_TEXT_CHARS:
            cut = clause.rfind(" ", 0, MAX_TEXT_CHARS)
            cut = cut if cut > 0 else MAX_TEXT_CHARS
            pieces.append(clause[:cut].strip())
            clause = clause[cut:].strip()
        candidate = f"{current} {clause}".strip() if current else clause
        if len(candidate) <= PHRASE_TARGET_CHARS:
            current = candidate
        else:
            if current:
                pieces.append(current)
            current = clause
    if current:
        pieces.append(current)
    return [p for p in pieces if p]


def load_model() -> None:
    """Грузит веса один раз и держит в памяти для повторного использования."""
    with load_lock:
        if state["phase"] == "ready":
            return
        state["phase"] = "loading"
        state["error"] = ""
        started = time.perf_counter()
        try:
            import torch
            from qwen_tts import Qwen3TTSModel

            if not torch.cuda.is_available():
                raise RuntimeError("cuda_unavailable")
            if not os.path.isdir(MODEL_DIR):
                raise RuntimeError("model_missing")

            try:
                model = Qwen3TTSModel.from_pretrained(
                    MODEL_DIR, device_map="cuda:0", dtype=torch.bfloat16,
                    attn_implementation="sdpa")
            except Exception:
                model = Qwen3TTSModel.from_pretrained(
                    MODEL_DIR, device_map="cuda:0", dtype=torch.bfloat16)

            state["model"] = model
            state["load_seconds"] = round(time.perf_counter() - started, 2)
            state["phase"] = "ready"
            # Прогрев: первый вызов всегда заметно дольше из-за аллокаций CUDA.
            try:
                wavs, sr = model.generate_voice_design(
                    text="Раз.", language="Russian", instruct="Молодой женский голос.")
                state["sample_rate"] = int(sr)
                del wavs
            except Exception:
                pass
        except Exception as exc:  # noqa: BLE001 - тип ошибки идёт в UI
            state["phase"] = "failed"
            state["error"] = type(exc).__name__
            state["model"] = None


def _sample_rate(model) -> int:
    for name in ("sample_rate", "sampling_rate"):
        value = getattr(model, name, None)
        if isinstance(value, int) and value > 0:
            return value
    return 24000


def create_app() -> FastAPI:
    app = FastAPI(title="NERO TTS", version="0.1.0", docs_url=None, redoc_url=None,
                  openapi_url=None, redirect_slashes=False)

    @app.middleware("http")
    async def boundary(request: Request, call_next):
        if "origin" in request.headers:
            return JSONResponse(status_code=403, content={"error": "forbidden_origin"})
        if request.url.path in ("/health", "/internal/tts/status"):
            return await call_next(request)
        token = os.environ.get("NERO_TTS_TOKEN", "")
        provided = request.headers.get("authorization", "")
        if not token or not secrets.compare_digest(
                provided.encode("utf-8", "ignore"), f"Bearer {token}".encode("ascii", "ignore")):
            return JSONResponse(status_code=401, content={"error": "unauthorized"})
        return await call_next(request)

    @app.get("/health")
    async def health():
        return {"service": "nero-tts", "status": "ok"}

    @app.get("/internal/tts/status")
    async def status():
        count = state["synth_count"]
        return JSONResponse({
            "phase": state["phase"],
            "error": state["error"] or None,
            "load_seconds": state["load_seconds"],
            "sample_rate": state["sample_rate"],
            "synth_count": count,
            "avg_synth_seconds": round(state["total_synth_seconds"] / count, 2) if count else 0.0,
            "avg_rtf": round(state["total_synth_seconds"] / state["total_audio_seconds"], 2)
            if state["total_audio_seconds"] else 0.0,
            "voices": sorted(VOICE_PRESETS),
            "model": "Qwen3-TTS-12Hz-1.7B-VoiceDesign",
            "local_only": True,
        }, headers={"Cache-Control": "no-store"})

    @app.post("/internal/tts/load")
    async def load():
        if state["phase"] in ("loading", "ready"):
            return {"phase": state["phase"]}
        threading.Thread(target=load_model, daemon=True).start()
        return {"phase": "loading"}

    @app.post("/internal/tts/unload")
    async def unload():
        with load_lock, synth_lock:
            state["model"] = None
            state["phase"] = "disabled"
        _free_vram()
        return {"phase": state["phase"]}

    @app.post("/internal/tts/cancel")
    async def cancel(payload: GenerationRequest):
        # Явная остановка: клиент сообщает номер новой активной очереди, и все
        # запросы со старым номером становятся устаревшими. Ноль означает новую
        # клиентскую сессию (перезагрузка WebView, dev hot-reload): сбрасываем
        # счётчик, иначе свежий клиент получил бы 409 на первой же озвучке.
        global generation
        with generation_lock:
            generation = 0 if payload.generation == 0 else max(
                generation, payload.generation)
        return {"generation": generation}

    @app.post("/internal/tts/split")
    async def split(payload: SplitRequest):
        return {"phrases": split_sentences(payload.text)}

    @app.post("/internal/tts/synthesize")
    async def synthesize(payload: SynthesizeRequest):
        global generation
        # Номер очереди приходит от клиента и монотонно растёт: stop() в
        # frontend увеличивает его до того, как придут новые запросы. Держим
        # максимум, чтобы опережающий синтез фраз одной очереди не отклонялся.
        with generation_lock:
            if payload.generation > generation:
                generation = payload.generation
            current = generation
        # Меньший номер = запрос от уже прерванного ответа.
        if payload.generation and payload.generation < current:
            return JSONResponse(status_code=409, content={"status": "stale_generation"})
        if state["phase"] != "ready":
            # Первый запрос озвучки сам запускает загрузку: UI не обязан знать,
            # нажимал ли владелец «Загрузить модель». Отвечаем 503, а frontend
            # повторит после готовности.
            if state["phase"] in ("starting", "disabled", "failed"):
                threading.Thread(target=load_model, daemon=True).start()
            return JSONResponse(status_code=503, content={
                "status": "model_not_ready", "phase": state["phase"],
                "error": state["error"] or None})
        text = clean_text(payload.text)
        if not text:
            return JSONResponse(status_code=422, content={"status": "empty_text"})
        instruct = payload.instruct.strip() or VOICE_PRESETS.get(
            payload.voice, VOICE_PRESETS[DEFAULT_VOICE])
        try:
            wav, sample_rate, audio_seconds = await _synth_blocking(
                text, instruct, payload.language)
        except Exception as exc:  # noqa: BLE001
            return JSONResponse(status_code=502, content={
                "status": "synthesis_failed", "error": type(exc).__name__})
        if not wav:
            return JSONResponse(status_code=502, content={"status": "empty_audio"})
        return Response(content=wav, media_type="audio/wav", headers={
            "Cache-Control": "no-store",
            "X-Nero-Sample-Rate": str(sample_rate),
            "X-Nero-Audio-Seconds": f"{audio_seconds:.2f}",
            "X-Nero-Generation": str(current),
        })

    @app.exception_handler(Exception)
    async def internal_error(_request: Request, _exc: Exception):
        return JSONResponse(status_code=500, content={"error": "internal_error"},
                            headers={"Cache-Control": "no-store"})

    return app


async def _synth_blocking(text: str, instruct: str, language: str):
    import asyncio
    return await asyncio.get_running_loop().run_in_executor(
        None, _synth_phrase, text, instruct, language)


def _synth_phrase(text: str, instruct: str, language: str):
    import numpy as np
    import soundfile as sf

    model = state["model"]
    if model is None:
        raise RuntimeError("model_unloaded")

    started = time.perf_counter()
    with synth_lock:
        wavs, sr = model.generate_voice_design(
            text=text, language=language, instruct=instruct)
    elapsed = time.perf_counter() - started

    if not wavs:
        raise RuntimeError("empty_audio")
    audio = np.asarray(wavs[0], dtype="float32").reshape(-1)
    if audio.size == 0:
        raise RuntimeError("empty_audio")

    sample_rate = int(sr) or _sample_rate(model)
    peak = float(np.max(np.abs(audio)))
    if peak > 1.0:
        audio = audio / peak

    buffer = io.BytesIO()
    sf.write(buffer, audio, sample_rate, format="WAV", subtype="PCM_16")

    audio_seconds = audio.size / sample_rate
    state["synth_count"] += 1
    state["total_synth_seconds"] += elapsed
    state["total_audio_seconds"] += audio_seconds
    state["sample_rate"] = sample_rate
    return buffer.getvalue(), sample_rate, audio_seconds


def _free_vram() -> None:
    try:
        import gc
        import torch
        gc.collect()
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except Exception:
        pass


def main() -> int:
    if sys.version_info[:2] != (3, 12):
        print("NERO TTS requires Python 3.12.", file=sys.stderr)
        return 2
    # On Windows, importing torch in the load worker can deadlock with
    # Uvicorn's startup/import activity on the main thread. Import the runtime
    # before starting the server, leaving expensive weight loading in worker.
    try:
        # qwen_tts prints its optional flash-attn warning to stdout. Keep the
        # one-line JSON bootstrap as the first and only stdout protocol message.
        with redirect_stdout(sys.stderr):
            import torch  # noqa: F401
            from qwen_tts import Qwen3TTSModel  # noqa: F401
    except Exception as exc:
        print(f"NERO TTS runtime import failed: {type(exc).__name__}", file=sys.stderr)
        return 2
    # Bootstrap как у основного backend: привязка к свободному loopback-порту,
    # одна строка JSON в stdout. Токен генерируется здесь и не попадает ни в
    # аргументы командной строки, ни в переменные окружения родительского списка.
    token = secrets.token_hex(32)
    os.environ["NERO_TTS_TOKEN"] = token

    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    sock.listen(64)

    server = uvicorn.Server(uvicorn.Config(
        create_app(), log_level="warning", access_log=False, server_header=False,
        proxy_headers=False, timeout_graceful_shutdown=3))

    def parent_channel():
        # Выход родителя закрывает stdin: останавливаемся сами, без сирот.
        sys.stdin.buffer.readline()
        server.should_exit = True

    threading.Thread(target=parent_channel, daemon=True).start()
    if os.environ.get("NERO_TTS_PRELOAD", "1") != "0":
        threading.Thread(target=load_model, daemon=True).start()

    print(json.dumps({"port": sock.getsockname()[1], "token": token,
                      "model": "Qwen3-TTS-12Hz-1.7B-VoiceDesign"}), flush=True)
    try:
        server.run(sockets=[sock])
    finally:
        sock.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

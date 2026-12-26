"""Discord transport. AI, memory and TTS credentials stay in NERO Desktop."""
import asyncio
import audioop
import base64
import io
import json
import os
import subprocess
import struct
import sys
import threading
import time
import wave
from collections import Counter, deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

import discord
from nero_backend.discord_audio import StdinOpusAudio, test_tone_wav
from discord import app_commands
from discord.ext import voice_recv
import httpx
import imageio_ffmpeg
import webrtcvad
import voice_recv_dave
import davey
from nero_backend.activation_sound import DEFAULT_VOLUME, activation_source, parse_volume
from nero_backend.discord_dave_diagnostics import DiagnosticVoiceRecvClient, session_snapshot
from nero_backend.wake_words import after_wake, wake_diagnostic
from nero_backend.voice_dialogue import DialogueSettings, VoiceDialogue, farewell, followup
from nero_backend.stt_queue import STTQueue


def is_stop(command: str) -> bool:
    return command.lower().strip(" \t\n!,.:?") in {"стоп", "stop"}


def voice_failure(error: Exception, stage: str) -> str:
    """Only known library error strings; never echo arbitrary exception text."""
    if stage == "приём звука" and isinstance(error, discord.ClientException):
        if str(error) == "Not connected to voice.":
            return "приём звука: голосовое соединение закрылось до начала прослушивания"
        if str(error) == "Already receiving audio.":
            return "приём звука: прослушивание уже запущено"
        if str(error) == "DAVE voice session is not ready.":
            return "приём звука: DAVE-сессия Discord не подготовила ключи шифрования"
        if str(error) == "DAVE decryption is unavailable.":
            return "приём звука: несовместимость DAVE-декодера; обнови NERO до актуальной версии"
        if str(error).startswith("Unsupported encryption mode"):
            return "приём звука: Discord выбрал режим шифрования, который voice-recv не поддерживает"
        if str(error).startswith("Expected a callable for the \"after\" parameter"):
            return "приём звука: установленная версия voice-recv несовместима с обработчиком NERO"
        # At this point the exception comes from the local voice-recv startup
        # path. Include only a short, single-line diagnostic; no audio or
        # credentials are involved in the listener setup.
        detail = " ".join(str(error).split())[:120]
        if any(marker in detail.lower() for marker in ("token", "secret", "key", "authorization", "bearer")):
            detail = "диагностическое сообщение скрыто"
        return f"приём звука: {type(error).__name__}: {detail or 'неизвестная причина'}"
    code = getattr(error, "code", None)
    suffix = f", code {code}" if isinstance(code, int) else ""
    return f"{stage} ({type(error).__name__}{suffix})"


class TrackedAudio(discord.AudioSource):
    """Count Opus frames; expose FFmpeg's error to discord.py's player."""
    def __init__(self, source: discord.AudioSource):
        self.source = source
        self.packets = 0

    def read(self) -> bytes:
        packet = self.source.read()
        if packet:
            self.packets += 1
        return packet

    def is_opus(self) -> bool:
        return self.source.is_opus()

    @property
    def _current_error(self):
        return getattr(self.source, "_current_error", None)

    def cleanup(self) -> None:
        self.source.cleanup()


class LocalSTT:
    """Lazily launched local recognizer; voice never reaches the AI provider."""
    def __init__(self):
        self.child = None
        self.port = 0
        self.token = ""
        self.start_lock = asyncio.Lock()
        self.preload_task = None
        self.preload_status = "not_started"
        self.preload_ms = None
        self.worker_count = 1 if os.environ.get("NERO_DISCORD_STT_MODE") == "sequential" else 2
        self.slots = asyncio.Semaphore(self.worker_count)
        self.active_workers = 0

    async def start(self):
        async with self.start_lock:
            await self._start()

    async def _start(self):
        if self.child and self.child.poll() is None:
            return
        from nero_backend.runtime_paths import stt_command
        command, root = stt_command(self.worker_count == 2)
        environment = dict(os.environ)
        environment["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
        self.child = subprocess.Popen(
            command, cwd=root, env=environment,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        try:
            line = await asyncio.wait_for(asyncio.to_thread(self.child.stdout.readline), timeout=20)
            data = json.loads(line)
            self.port, self.token = int(data["port"]), str(data["token"])
            if self.port < 1 or len(self.token) != 64:
                raise ValueError("invalid STT bootstrap")
            if self.preload_task is not None:
                self.preload_task.cancel()
            self.preload_status, self.preload_ms = "loading", None
            self.preload_task = asyncio.create_task(self.preload())
        except asyncio.CancelledError:
            self.stop()
            raise
        except (ValueError, KeyError, TypeError, asyncio.TimeoutError):
            self.stop()
            raise RuntimeError("local_stt_unavailable")

    async def preload(self):
        try:
            async with httpx.AsyncClient(timeout=90, trust_env=False) as http:
                response = await http.post(f"http://127.0.0.1:{self.port}/preload",
                                           headers={"Authorization": f"Bearer {self.token}"})
            result = response.json()
            status = result.get("status") if isinstance(result, dict) else None
            self.preload_status = status if status in ("ready", "model_missing") else "failed"
            load_ms = result.get("model_load_ms") if isinstance(result, dict) else None
            self.preload_ms = load_ms if type(load_ms) in (int, float) and 0 <= load_ms <= 600_000 else None
        except (httpx.HTTPError, ValueError):
            self.preload_status = "failed"

    @staticmethod
    def pcm_metrics(pcm: bytes) -> dict[str, int | float | str]:
        samples = len(pcm) // 2
        values = struct.unpack(f"<{samples}h", pcm) if samples else ()
        absolute = [abs(value) for value in values]
        silence = sum(value < 400 for value in absolute)
        return {
            "bytes": len(pcm),
            "samples": samples,
            "duration_ms": round(samples / 16, 1),
            "sample_rate": 16000,
            "channels": 1,
            "format": "s16le",
            "rms": round(audioop.rms(pcm, 2) if pcm else 0, 1),
            "peak": max(absolute, default=0),
            "silence_pct": round((silence / samples) * 100, 1) if samples else 100.0,
        }

    async def recognize(self, pcm: bytes) -> tuple[str | None, str, dict]:
        started = time.perf_counter()
        async with self.slots:
            slot_wait_ms = round((time.perf_counter() - started) * 1000, 1)
            self.active_workers += 1
            try:
                text, status, metrics = await self._recognize(pcm)
                metrics["slot_wait_ms"] = slot_wait_ms
                return text, status, metrics
            finally:
                self.active_workers -= 1

    async def _recognize(self, pcm: bytes) -> tuple[str | None, str, dict]:
        metrics = self.pcm_metrics(pcm)
        if not 6400 <= len(pcm) <= 16_000 * 2 * 12:
            return None, "invalid_duration", metrics
        data = io.BytesIO()
        with wave.open(data, "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(16000)
            wav.writeframes(pcm)
        try:
            started = time.perf_counter()
            await self.start()
            metrics["startup_ms"] = round((time.perf_counter() - started) * 1000, 1)
            started = time.perf_counter()
            if self.preload_task is not None:
                try:
                    await asyncio.shield(self.preload_task)
                except asyncio.CancelledError:
                    if asyncio.current_task().cancelling():
                        raise
                    return None, "unavailable", metrics  # Another guild restarted the child.
            metrics["preload_wait_ms"] = round((time.perf_counter() - started) * 1000, 1)
            started = time.perf_counter()
            async with httpx.AsyncClient(timeout=90, trust_env=False) as http:
                response = await http.post(
                    f"http://127.0.0.1:{self.port}/transcribe",
                    headers={"Authorization": f"Bearer {self.token}"},
                    json={"audio": base64.b64encode(data.getvalue()).decode(), "language": "ru"},
                )
            metrics["http_ms"] = round((time.perf_counter() - started) * 1000, 1)
            metrics["http_status"] = response.status_code
            try:
                server_ms = float(response.headers.get("X-Nero-STT-Ms", "-1"))
                if 0 <= server_ms <= 600_000:
                    metrics["server_ms"] = server_ms
            except ValueError:
                pass
            result = response.json()
            if not isinstance(result, dict):
                return None, "protocol_error", metrics
            status = result.get("status")
            if status not in ("ok", "no_speech", "invalid_duration", "invalid_audio",
                              "model_missing", "transcription_failed"):
                return None, "protocol_error", metrics
            text = result.get("text")
            if status == "ok" and not isinstance(text, str):
                return None, "protocol_error", metrics
            for name in ("decode_ms", "vad_ms", "lock_wait_ms", "model_load_ms", "inference_ms"):
                value = result.get(name)
                if type(value) in (int, float) and 0 <= value <= 600_000:
                    metrics[name] = value
            reason = result.get("reason")
            if reason in ("rms_below_threshold", "stt_vad_below_3_frames", "whisper_no_segments",
                          "decode_failed", "outside_0.2_35s", "model_file_missing"):
                metrics["reason"] = reason
            if isinstance(result.get("vad_frames"), int):
                metrics["stt_vad_frames"] = result["vad_frames"]
                metrics["stt_vad_voiced"] = result.get("vad_voiced", 0)
            return text if status == "ok" else None, status, metrics
        except (OSError, RuntimeError):
            return None, "unavailable", metrics
        except httpx.HTTPError as error:
            metrics["http_ms"] = round((time.perf_counter() - started) * 1000, 1)
            return None, f"http_{type(error).__name__}", metrics
        except ValueError:
            return None, "protocol_error", metrics

    def stop(self):
        if self.preload_task is not None:
            self.preload_task.cancel()
            self.preload_task = None
        if self.child and self.child.poll() is None:
            self.child.terminate()
            try:
                self.child.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.child.kill()
                self.child.wait(timeout=3)
        self.child = None


@dataclass
class SpeakerAudio:
    vad: webrtcvad.Vad = field(default_factory=lambda: webrtcvad.Vad(2))
    resampler: tuple | None = None
    pending: bytearray = field(default_factory=bytearray)
    preroll: deque = field(default_factory=lambda: deque(maxlen=10))
    speech: bytearray = field(default_factory=bytearray)
    last_active: float = 0
    last_packet: float = 0


class Segmenter:
    """Frame decoded 48 kHz stereo PCM for per-speaker WebRTC VAD."""
    FRAME_BYTES = 640
    MAX_BYTES = 16_000 * 2 * 12

    def __init__(self):
        self.speakers: dict[tuple[int, int], SpeakerAudio] = {}
        self.dropped_short = Counter()

    def feed(self, key: tuple[int, int], pcm48: bytes, now: float):
        # Opus supports decoded durations in 2.5 ms increments (120 stereo samples).
        if not pcm48 or len(pcm48) % 480 or len(pcm48) > 3840 * 6:
            return None
        speaker = self.speakers.get(key)
        if speaker is None:
            speaker = self.speakers[key] = SpeakerAudio()
        speaker.last_packet = now
        mono = audioop.tomono(pcm48, 2, 0.5, 0.5)
        samples, speaker.resampler = audioop.ratecv(mono, 2, 1, 48000, 16000, speaker.resampler)
        speaker.pending.extend(samples)
        any_active = False
        while len(speaker.pending) >= self.FRAME_BYTES:
            frame = bytes(speaker.pending[:self.FRAME_BYTES])
            del speaker.pending[:self.FRAME_BYTES]
            active = speaker.vad.is_speech(frame, 16000)
            if active:
                if not speaker.speech:
                    speaker.speech.extend(b"".join(speaker.preroll))
                    speaker.preroll.clear()
                speaker.last_active = now
                any_active = True
            if speaker.speech or active:
                if len(speaker.speech) < self.MAX_BYTES:
                    speaker.speech.extend(frame)
            else:
                speaker.preroll.append(frame)
        return any_active

    def ready(self, now: float):
        for key, speaker in list(self.speakers.items()):
            if speaker.speech and (now - speaker.last_active >= 0.75 or len(speaker.speech) >= self.MAX_BYTES):
                audio = bytes(speaker.speech)
                speaker.speech.clear()
                if len(audio) >= 6400:
                    yield key, audio
                else:
                    self.dropped_short[key[0]] += 1
            if not speaker.speech and now - speaker.last_packet >= 1:
                self.speakers.pop(key)

    def clear_guild(self, guild_id: int):
        for key in list(self.speakers):
            if key[0] == guild_id:
                self.speakers.pop(key)
        self.dropped_short.pop(guild_id, None)


@dataclass
class ActivationPlayback:
    reply_idle: asyncio.Event = field(default_factory=asyncio.Event)
    tasks: set[asyncio.Task] = field(default_factory=set)
    playing: bool = False
    echo_until: float = 0

    def __post_init__(self):
        self.reply_idle.set()


async def run(*, read_activation_updates: bool = False):
    if not voice_recv_dave.install():
        raise RuntimeError("discord_voice_dave_unavailable")
    token = os.environ["NERO_DISCORD_TOKEN"]
    relay_url = os.environ["NERO_RELAY_URL"]
    link_url = relay_url.rsplit("/", 1)[0] + "/link/claim"
    memory_consent_url = relay_url.rsplit("/", 1)[0] + "/memory/consent"
    automatic_memory_url = relay_url.rsplit("/", 1)[0] + "/memory/automatic"
    server_memory_url = relay_url.rsplit("/", 1)[0] + "/memory/server"
    episode_memory_url = relay_url.rsplit("/", 1)[0] + "/memory/episodes"
    history_url = relay_url.rsplit("/", 1)[0] + "/history"
    speech_url = os.environ["NERO_RELAY_SPEECH_URL"]
    relay_token = os.environ["NERO_RELAY_TOKEN"]
    model_id = os.environ["NERO_MODEL_ID"]
    style = os.environ.get("NERO_PERSONALITY_STYLE", "adaptive")
    voice_id = os.environ.get("NERO_VOICE_ID", "")
    voice_model = os.environ.get("NERO_VOICE_MODEL_ID", "")
    speech_provider = os.environ.get("NERO_DISCORD_SPEECH_PROVIDER", "resellapi")
    if speech_provider not in ("resellapi", "elevenlabs", "registered", "disabled"):
        raise ValueError("invalid_speech_provider")
    speech_label = {"elevenlabs": "ElevenLabs", "resellapi": "ResellAPI", "registered": "Назначенный TTS", "disabled": "TTS не назначен"}[speech_provider]
    intents = discord.Intents.default()
    intents.message_content = True
    client = discord.Client(intents=intents)
    tree = app_commands.CommandTree(client)
    voice_commands = app_commands.Group(name="nero", description="Управление NERO в голосовом канале")
    loop = asyncio.get_running_loop()
    activation_volume = parse_volume(os.environ.get("NERO_ACTIVATION_VOLUME", str(DEFAULT_VOLUME)))
    if activation_volume is None:
        activation_volume = DEFAULT_VOLUME
    volume_reader = None
    dialogue_settings = DialogueSettings.parse(os.environ.get("NERO_VOICE_DIALOGUE", "")) or DialogueSettings()
    dialogues: dict[int, VoiceDialogue] = {}
    channel_epochs: dict[int, int] = {}

    def update_dialogue(settings):
        nonlocal dialogue_settings
        dialogue_settings = settings
        for dialogue in dialogues.values():
            dialogue.close()

    def update_volume(volume):
        nonlocal activation_volume
        activation_volume = volume

    def read_volume():
        # Use the inherited pipe directly so a waiting read holds no Python IO
        # lock during shutdown. The native parent sends one integer per line.
        pending = b""
        while chunk := os.read(sys.stdin.fileno(), 64):
            *lines, pending = (pending + chunk).split(b"\n")
            for line in lines:
                value = line.decode("ascii", errors="replace").strip()
                if value.startswith("dialogue:"):
                    settings = DialogueSettings.parse(value.removeprefix("dialogue:"))
                    if settings is not None:
                        try:
                            loop.call_soon_threadsafe(update_dialogue, settings)
                        except RuntimeError:
                            return
                    continue
                volume = parse_volume(value)
                if volume is not None:
                    try:
                        loop.call_soon_threadsafe(update_volume, volume)
                    except RuntimeError:
                        return
    stt = LocalSTT()
    segmenter = Segmenter()
    channels: dict[int, voice_recv.VoiceRecvClient] = {}
    joining: set[int] = set()
    synced_guilds: set[int] = set()
    queues: dict[int, asyncio.Queue] = {}
    segments: dict[int, STTQueue] = {}
    audio_locks: dict[int, asyncio.Lock] = {}
    activation_playback: dict[int, ActivationPlayback] = {}
    workers: dict[int, asyncio.Task] = {}
    recognizers: dict[int, asyncio.Task] = {}
    tasks: set[asyncio.Task] = set()
    generations: dict[int, int] = {}
    diagnostics: dict[int, Counter] = {}
    stt_traces: dict[int, deque] = {}
    speakers_seen: dict[int, set[int]] = {}
    last_stage: dict[int, str] = {}
    playing_guilds: set[int] = set()
    working_guilds: set[int] = set()

    async def post_relay(url, payload):
        # Service memory is queued separately; this waits for the main reply only.
        async with httpx.AsyncClient(timeout=150, trust_env=False) as http:
            response = await http.post(url, json=payload,
                                       headers={"Authorization": f"Bearer {relay_token}"})
        return response.json()

    async def relay(payload):
        return await post_relay(relay_url, payload)

    def actor_payload(user):
        return {"user_id": str(user.id), "display_name": user.display_name[:120] or "Участник Discord"}

    async def deliver_private_memory(user_id: int, text: str, user=None) -> str:
        try:
            recipient = user or client.get_user(user_id) or await client.fetch_user(user_id)
            if recipient.id == user_id:
                await recipient.send(text[:1950], allowed_mentions=discord.AllowedMentions.none())
                return "Ответ о памяти отправлен в личные сообщения."
        except discord.HTTPException:
            pass
        return "Не удалось отправить личное сообщение. Используйте приватную команду /nero memory."

    async def voice_display_name(guild, user_id):
        member = guild.get_member(user_id)
        try:
            # Voice does not include a message author. A fresh member lookup
            # picks up renamed nicknames without requiring a privileged intent.
            fresh = await asyncio.wait_for(guild.fetch_member(user_id), timeout=1.5)
            member = fresh
        except (discord.HTTPException, asyncio.TimeoutError, OSError):
            pass
        return (member.display_name[:120] if member else "") or "Участник Discord"

    async def play_phrase(guild_id: int, phrase: str, generation: int, *, reply=False) -> bool:
        stats = diagnostics[guild_id]
        playing_guilds.add(guild_id)
        try:
            return await _play_phrase(guild_id, phrase, generation, stats, reply=reply)
        finally:
            playing_guilds.discard(guild_id)

    async def _play_phrase(guild_id: int, phrase: str, generation: int, stats: Counter, *, reply: bool) -> bool:
        stats["tts_requested"] += 1
        last_stage[guild_id] = "синтез"
        async with httpx.AsyncClient(timeout=145, trust_env=False) as http:
            response = await http.post(
                speech_url,
                json={"text": phrase, "voice_id": voice_id, "model_id": voice_model, "provider": speech_provider},
                headers={"Authorization": f"Bearer {relay_token}"},
            )
        if response.status_code != 200 or not 100 <= len(response.content) <= 4 * 1024 * 1024:
            stats["tts_failed"] += 1
            return False
        voice = channels.get(guild_id)
        if not voice or not voice.is_connected() or generation != generations.get(guild_id, 0):
            return False
        source = StdinOpusAudio(
            io.BytesIO(response.content), pipe=True,
            executable=imageio_ffmpeg.get_ffmpeg_exe(),
        )
        if reply:
            # Keep acknowledgements behind all remaining phrases of this reply.
            activation_playback[guild_id].reply_idle.clear()
        return await play_audio_source(guild_id, source, generation)

    async def play_audio_source(guild_id: int, source: discord.AudioSource, generation: int) -> bool:
        lock = audio_locks.get(guild_id)
        if lock is None:
            source.cleanup()
            return False
        try:
            await lock.acquire()
        except asyncio.CancelledError:
            source.cleanup()
            raise
        try:
            return await send_audio_source(guild_id, source, generation)
        finally:
            lock.release()

    async def send_audio_source(guild_id: int, source: discord.AudioSource, generation: int,
                                *, cue: ActivationPlayback | None = None) -> bool:
        voice = channels.get(guild_id)
        if not voice or not voice.is_connected() or generation != generations.get(guild_id, 0):
            source.cleanup()
            return False
        if voice._connection.dave_protocol_version and not voice._connection.can_encrypt:
            # Discord can finish the voice handshake before the MLS/DAVE group
            # has supplied usable keys. Give its websocket a short opportunity
            # to process the welcome/commit before failing this playback.
            for _ in range(60):
                if not voice.is_connected() or generation != generations.get(guild_id, 0):
                    source.cleanup()
                    return False
                if voice._connection.can_encrypt:
                    break
                await asyncio.sleep(0.25)
            if not voice._connection.can_encrypt:
                diagnostics[guild_id]["dave_not_ready"] += 1
                last_stage[guild_id] = "DAVE не готов"
                source.cleanup()
                return False
        tracked = TrackedAudio(source)
        finished: asyncio.Future[str | None] = loop.create_future()

        def after(error):
            kind = type(error).__name__ if error is not None else None
            loop.call_soon_threadsafe(
                lambda: finished.set_result(kind) if not finished.done() else None
            )

        started = False
        try:
            if cue is not None:
                cue.playing = True
            voice.play(tracked, after=after)
            started = True
            if cue is None:
                diagnostics[guild_id]["play_started"] += 1
                last_stage[guild_id] = "отправка аудио"
            kind = await asyncio.wait_for(finished, timeout=180 if cue is None else 3)
        except (asyncio.TimeoutError, discord.DiscordException, OSError):
            if started and voice.is_playing():
                voice.stop_playing()
            elif not started:
                tracked.cleanup()
            if cue is None:
                diagnostics[guild_id]["play_failed"] += 1
                last_stage[guild_id] = "ошибка отправки аудио"
            return False
        finally:
            if cue is not None:
                cue.playing = False
                if started:
                    cue.echo_until = loop.time() + 0.22
        if cue is not None:
            return kind is None and tracked.packets > 0 and generations.get(guild_id, 0) == generation
        diagnostics[guild_id]["opus_packets"] += tracked.packets
        if kind is not None or tracked.packets == 0:
            diagnostics[guild_id]["play_failed"] += 1
            if tracked.packets == 0:
                diagnostics[guild_id]["ffmpeg_empty"] += 1
            last_stage[guild_id] = f"ошибка аудио ({kind or 'нет Opus-пакетов'})"
            return False
        if generation != generations.get(guild_id, 0) or guild_id not in channels:
            return False
        diagnostics[guild_id]["play_completed"] += 1
        last_stage[guild_id] = "Opus отправлен"
        return True

    async def play_activation(guild_id: int, generation: int, state: ActivationPlayback):
        lock = audio_locks[guild_id]
        while True:
            await state.reply_idle.wait()
            async with lock:
                if not state.reply_idle.is_set():
                    continue
                if not activation_volume or channels.get(guild_id) is None:
                    return
                try:
                    ok = await send_audio_source(guild_id, activation_source(activation_volume), generation, cue=state)
                except (OSError, ValueError, wave.Error):
                    ok = False
                diagnostics[guild_id]["cue_played" if ok else "cue_failed"] += 1
                return

    async def voice_worker(guild_id: int):
        queue = queues[guild_id]
        cue = activation_playback[guild_id]
        dialogue = dialogues[guild_id]
        while guild_id in channels:
            try:
                user_id, text, channel_id, acknowledgement, ticket = await asyncio.wait_for(queue.get(), timeout=1)
                working_guilds.add(guild_id)
                diagnostics[guild_id]["ai_requested"] += 1
                last_stage[guild_id] = "запрос к AI"
                generation = generations.get(guild_id, 0)
                guild = client.get_guild(guild_id)
                if not guild or str(channels[guild_id].channel.id) != channel_id:
                    continue
                payload = {
                    "server_id": str(guild_id), "channel_id": channel_id, "source": "discord_voice",
                    "user_id": str(user_id),
                    "display_name": await voice_display_name(guild, user_id),
                    "content": text, "model_id": model_id, "personality_style": style,
                }
                # The Desktop gateway selects accepted recent turns by participant/channel.
                # Activation tickets and their 15s window never own conversation history.
                result = await relay(payload)
                if generation != generations.get(guild_id, 0) or result.get("status") != "ok":
                    diagnostics[guild_id]["ai_failed"] += 1
                    continue
                if result.get("private_text"):
                    answer = await deliver_private_memory(user_id, result["private_text"])
                elif result.get("text"):
                    diagnostics[guild_id]["ai_answered"] += 1
                    answer = result["text"]
                else:
                    diagnostics[guild_id]["ai_failed"] += 1
                    continue
                # 600 chars is the backend per-job bound; never bill per token.
                words = answer.split()
                chunks = []
                current = ""
                for word in words:
                    if len(current) + len(word) + 1 > 500:
                        if current:
                            chunks.append(current)
                        current = ""
                    current = f"{current} {word}".strip()[:500]
                if current:
                    chunks.append(current)
                if acknowledgement is not None:
                    await acknowledgement
                for phrase in chunks[:8]:
                    if generation != generations.get(guild_id, 0) or str(channels[guild_id].channel.id) != channel_id:
                        break
                    if not await play_phrase(guild_id, phrase, generation, reply=True):
                        break
                else:
                    if chunks and str(channels[guild_id].channel.id) == channel_id and not result.get("private_text"):
                        dialogue.complete(ticket, loop.time(), dialogue_settings)
            except asyncio.TimeoutError:
                continue
            except (httpx.HTTPError, ValueError, discord.DiscordException, OSError):
                diagnostics[guild_id]["worker_failed"] += 1
                print("VOICE_REQUEST_FAILED", flush=True)
            finally:
                working_guilds.discard(guild_id)
                cue.reply_idle.set()

    async def process_segment(key, audio, captured, channel_id, channel_epoch, enqueued_at, result):
        guild_id, user_id = key
        diagnostics[guild_id]["segments"] += 1
        last_stage[guild_id] = "локальный STT"
        text, stt_status, metrics, queue_ms = result
        age_ms = round((loop.time() - captured) * 1000, 1)
        voice = channels.get(guild_id)
        if voice is None or not voice.is_connected() or str(voice.channel.id) != channel_id or channel_epochs.get(guild_id, 0) != channel_epoch:
            return
        diagnostics[guild_id][f"stt_{stt_status}"] += 1
        diagnostics[guild_id]["stt_finished"] += 1
        stats = diagnostics[guild_id]
        stats["stt_latency_total_ms"] += age_ms
        stats["stt_latency_max_ms"] = max(stats["stt_latency_max_ms"], age_ms)
        stats["stt_queue_total_ms"] += queue_ms
        stats["stt_queue_max_ms"] = max(stats["stt_queue_max_ms"], queue_ms)
        if not text:
            diagnostics[guild_id][f"empty_{metrics.get('reason') or stt_status}"] += 1
        stt_traces.setdefault(guild_id, deque(maxlen=3)).append({
            "duration_ms": metrics["duration_ms"],
            "samples": metrics["samples"],
            "sample_rate": metrics["sample_rate"],
            "channels": metrics["channels"],
            "format": metrics["format"],
            "rms": metrics["rms"],
            "peak": metrics["peak"],
            "silence_pct": metrics["silence_pct"],
            "status": stt_status,
            "reason": metrics.get("reason"),
            "http_ms": metrics.get("http_ms", 0),
            "stt_vad_frames": metrics.get("stt_vad_frames", 0),
            "stt_vad_voiced": metrics.get("stt_vad_voiced", 0),
            "queue_ms": queue_ms,
            "age_ms": age_ms,
            **{name: metrics.get(name, "-") for name in (
                "startup_ms", "preload_wait_ms", "server_ms", "decode_ms", "vad_ms", "lock_wait_ms", "model_load_ms", "inference_ms",
            )},
        })
        last_stage[guild_id] = f"STT: {stt_status}"
        if not text:
            diagnostics[guild_id]["stt_empty"] += 1
            return
        diagnostics[guild_id]["transcribed"] += 1
        command = after_wake(text)
        dialogue = dialogues[guild_id]
        owner = (user_id, guild_id, channel_id)
        available = dialogue.available(owner, captured, dialogue_settings)
        if farewell(text if command is None else command) and (command is not None or available):
            if dialogue.owner == owner:
                dialogue.close()
            return
        if command is None:
            if not available or not followup(text):
                diagnostics[guild_id]["wake_missed"] += 1
                diagnostics[guild_id][wake_diagnostic(text)] += 1
                return
        else:
            diagnostics[guild_id]["wake_detected"] += 1
            last_stage[guild_id] = "wake phrase распознана"
        if command is not None and is_stop(command):
            diagnostics[guild_id]["voice_stop_ignored"] += 1
            return
        queue = queues[guild_id]
        if queue.full():
            diagnostics[guild_id]["reply_queue_full"] += 1
            return
        acknowledgement = None
        if activation_volume and (command is not None or dialogue_settings.repeat_cue):
            state = activation_playback[guild_id]
            acknowledgement = asyncio.create_task(play_activation(guild_id, generations.get(guild_id, 0), state))
            state.tasks.add(acknowledgement)
            acknowledgement.add_done_callback(state.tasks.discard)
            diagnostics[guild_id]["cue_queued"] += 1
        if command is None and available and loop.time() >= dialogue.deadline:
            diagnostics[guild_id]["dialogue_late_stt"] += 1
        ticket = dialogue.begin(owner)
        queue.put_nowait((user_id, text if command is None else command or "Привет!", channel_id, acknowledgement, ticket))
        diagnostics[guild_id]["queued"] += 1

    async def recognize_segments(guild_id: int):
        queue = segments[guild_id]
        async def recognize(item):
            queue_ms = round((loop.time() - item[5]) * 1000, 1)
            text, status, metrics = await stt.recognize(item[1])
            return text, status, metrics, queue_ms + metrics.get("slot_wait_ms", 0)

        async def deliver(item, task):
            try:
                await process_segment(*item, task.result())
            except Exception as error:
                diagnostics[guild_id]["stt_worker_failed"] += 1
                last_stage[guild_id] = f"ошибка STT ({type(error).__name__})"
        await queue.run(recognize, deliver)

    async def segment_loop():
        while True:
            await asyncio.sleep(0.25)
            for key, audio in segmenter.ready(loop.time()):
                guild_id = key[0]
                if guild_id in segments:
                    try:
                        segments[guild_id].put_nowait((key, audio, segmenter.speakers[key].last_active,
                                                        str(channels[guild_id].channel.id), channel_epochs.get(guild_id, 0), loop.time()))
                        stats = diagnostics[guild_id]
                        stats["stt_queue_peak"] = max(stats["stt_queue_peak"], segments[guild_id].qsize())
                    except asyncio.QueueFull:
                        diagnostics[guild_id]["stt_queue_full"] += 1

    async def leave_voice(guild_id: int) -> None:
        dialogues.pop(guild_id, None)
        generations[guild_id] = generations.get(guild_id, 0) + 1
        voice = channels.pop(guild_id, None)
        pending = [task for task in (workers.pop(guild_id, None), recognizers.pop(guild_id, None)) if task]
        cue = activation_playback.pop(guild_id, None)
        if cue is not None:
            pending.extend(cue.tasks)
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        segmenter.clear_guild(guild_id)
        speakers_seen.pop(guild_id, None)
        queues.pop(guild_id, None)
        segments.pop(guild_id, None)
        audio_locks.pop(guild_id, None)
        if voice:
            await voice.disconnect(force=True)
        playing_guilds.discard(guild_id)
        working_guilds.discard(guild_id)
        last_stage[guild_id] = "отключено"

    async def join_voice(member: discord.Member) -> tuple[bool, str]:
        if not member.voice or not isinstance(member.voice.channel, discord.VoiceChannel):
            return False, "Сначала зайди в голосовой канал."
        guild_id = member.guild.id
        if guild_id in channels or guild_id in joining:
            return False, "NERO уже в голосовом канале или подключается."
        if not voice_id or not voice_model:
            return False, "Назначь совместимый TTS в desktop → AI-провайдеры → Голос. Локальный Qwen пока доступен только в Desktop."
        me = member.guild.me
        permissions = member.voice.channel.permissions_for(me) if me else None
        if permissions and (not permissions.connect or not permissions.speak):
            return False, "У NERO нет прав Connect и Speak в этом голосовом канале."
        stage = "локальный STT"
        joining.add(guild_id)
        try:
            await stt.start()
            stage = "подключение Discord"
            voice = await member.voice.channel.connect(
                cls=DiagnosticVoiceRecvClient, timeout=30.0, reconnect=True,
                self_deaf=False, self_mute=False,
            )
            stage = "приём звука"
            for _ in range(20):
                if voice.is_connected():
                    break
                await asyncio.sleep(0.25)
            if not voice.is_connected():
                raise discord.ClientException("Not connected to voice.")
            diagnostics[guild_id] = Counter()
            stt_traces[guild_id] = deque(maxlen=3)
            speakers_seen[guild_id] = set()
            last_stage[guild_id] = (
                "подключено" if not voice._connection.dave_protocol_version or voice._connection.can_encrypt
                else "подключено, ожидание ключей DAVE"
            )

            def deliver(user_id, pcm):
                if channels.get(guild_id) is not voice:
                    return
                counters = diagnostics[guild_id]
                cue = activation_playback[guild_id]
                if cue.playing or loop.time() < cue.echo_until:
                    counters["cue_echo_guard"] += 1
                    return
                if user_id is None:
                    counters["unknown_sender"] += 1
                    return
                if not pcm:
                    counters["empty_pcm"] += 1
                    return
                speakers_seen[guild_id].add(user_id)
                counters["pcm_frames"] += 1
                active = segmenter.feed((guild_id, user_id), pcm, loop.time())
                if active is True:
                    counters["vad_voiced"] += 1
                elif active is None:
                    counters["invalid_pcm"] += 1

            def receive(user, data):
                user_id = user.id if user else voice._get_id_from_ssrc(data.packet.ssrc)
                if not getattr(user, "bot", False) and (client.user is None or user_id != client.user.id):
                    loop.call_soon_threadsafe(deliver, user_id, data.pcm)

            def listener_done(error):
                def report():
                    if channels.get(guild_id) is voice:
                        diagnostics[guild_id]["receiver_stopped"] += 1
                        if error is not None:
                            diagnostics[guild_id]["receiver_failed"] += 1
                            last_stage[guild_id] = voice_failure(error, "приём звука")
                loop.call_soon_threadsafe(report)

            channels[guild_id] = voice
            queues[guild_id] = asyncio.Queue(maxsize=4)
            segments[guild_id] = STTQueue(stt.worker_count, maxsize=8)
            diagnostics[guild_id]["stt_started_at"] = loop.time()
            audio_locks[guild_id] = asyncio.Lock()
            activation_playback[guild_id] = ActivationPlayback()
            dialogues[guild_id] = VoiceDialogue()
            await voice_recv_dave.listen(voice, voice_recv.BasicSink(receive, decode=True), after=listener_done)
            workers[guild_id] = asyncio.create_task(voice_worker(guild_id))
            recognizers[guild_id] = asyncio.create_task(recognize_segments(guild_id))
            dave_note = (
                " Discord ещё согласует ключи DAVE; приём и отправка аудио начнутся после готовности сессии."
                if voice._connection.dave_protocol_version and not voice._connection.can_encrypt else ""
            )
            return True, f"NERO подключена и слушает голосовой канал. Обращайся «Неро».{dave_note} Озвучка расходует кредиты {speech_label}."
        except (OSError, RuntimeError, ValueError, discord.DiscordException, asyncio.TimeoutError) as error:
            await leave_voice(guild_id)
            partial = member.guild.voice_client
            if partial:
                try:
                    await partial.disconnect(force=True)
                except (discord.DiscordException, OSError):
                    partial.cleanup()
            return False, f"Голосовой режим не запущен: {voice_failure(error, stage)}."
        finally:
            joining.discard(guild_id)

    @voice_commands.command(name="join", description="Подключить NERO к твоему голосовому каналу")
    async def nero_join(interaction: discord.Interaction):
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message("Команда доступна только на сервере.", ephemeral=True)
            return
        if not interaction.user.guild_permissions.manage_guild:
            await interaction.response.send_message("Нужны права управления сервером.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        _, message = await join_voice(interaction.user)
        await interaction.followup.send(message, ephemeral=True)

    @voice_commands.command(name="leave", description="Отключить NERO от голосового канала")
    async def nero_leave(interaction: discord.Interaction):
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message("Команда доступна только на сервере.", ephemeral=True)
            return
        if not interaction.user.guild_permissions.manage_guild:
            await interaction.response.send_message("Нужны права управления сервером.", ephemeral=True)
            return
        if interaction.guild.id in joining:
            await interaction.response.send_message("Подключение ещё идёт. Повтори /nero leave после него.", ephemeral=True)
            return
        await leave_voice(interaction.guild.id)
        await interaction.response.send_message("NERO покинула голосовой канал.", ephemeral=True)

    @voice_commands.command(name="status", description="Диагностика голосового тракта без текста и аудио")
    async def nero_status(interaction: discord.Interaction):
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message("Команда доступна только на сервере.", ephemeral=True)
            return
        if not interaction.user.guild_permissions.manage_guild:
            await interaction.response.send_message("Нужны права управления сервером.", ephemeral=True)
            return
        guild_id = interaction.guild.id
        voice = channels.get(guild_id)
        if not voice:
            await interaction.response.send_message("NERO не подключена к голосовому каналу.", ephemeral=True)
            return
        stats = diagnostics.get(guild_id, Counter())
        traces = stt_traces.get(guild_id, ())
        pending_stt = segments[guild_id].qsize()
        pending_responses = queues[guild_id].qsize()
        speaker_count = len(speakers_seen.get(guild_id, ()))
        dave_stats = voice_recv_dave.summary()
        dave_state = session_snapshot(voice)
        keys = (
            "pcm_frames", "empty_pcm", "invalid_pcm", "unknown_sender", "vad_voiced",
            "segments", "stt_empty", "transcribed", "wake_missed", "wake_detected",
            "ai_requested", "ai_answered", "ai_failed", "tts_requested",
            "tts_failed", "play_started", "opus_packets", "play_completed",
            "play_failed", "ffmpeg_empty", "dave_not_ready", "worker_failed", "receiver_failed",
            "prefix_present", "wake_not_at_start", "wake_absent",
            "stt_no_speech", "stt_invalid_duration", "stt_invalid_audio",
            "stt_model_missing", "stt_transcription_failed", "stt_protocol_error", "stt_unavailable",
            "receiver_stopped", "stt_worker_failed", "stt_queue_full", "queued", "reply_queue_full", "voice_stop_ignored",
            "cue_queued", "cue_played", "cue_failed", "cue_echo_guard",
        )
        summary = ", ".join(f"{key}={stats[key]}" for key in keys)
        stt_summary = "\n".join(
            f"#{index}: {item['duration_ms']}ms {item['sample_rate']}Hz/"
            f"{item['channels']}ch {item['format']} samples={item['samples']} "
            f"rms={item['rms']} peak={item['peak']} silence={item['silence_pct']}% "
            f"status={item['status']} reason={item['reason'] or '-'} inner_vad={item['stt_vad_voiced']}/"
            f"{item['stt_vad_frames']}\n"
            f"мс: queue={item['queue_ms']} age={item['age_ms']} startup={item['startup_ms']} "
            f"preload_wait={item['preload_wait_ms']} http={item['http_ms']} server={item['server_ms']} "
            f"decode={item['decode_ms']} vad={item['vad_ms']} lock={item['lock_wait_ms']} "
            f"load={item['model_load_ms']} inference={item['inference_ms']}"
            for index, item in enumerate(traces, 1)
        ) or "нет сегментов"
        events = ", ".join(f"{key}={voice.dave_events[key]}" for key in (
            "gateway_ready", "session_description", "prepare_epoch", "prepare_transition",
            "execute_transition", "session_prepare_transition", "session_execute_transition",
            "external_sender", "proposals", "welcome", "commit", "session_prepare_error",
            "session_execute_error", "welcome_error", "commit_error", "resumed",
        ))
        versions = (
            f"discord.py={discord.__version__}, "
            f"voice_recv={voice_recv.__version__}, "
            f"davey={getattr(davey, '__version__', 'unknown')}, "
            f"voice_recv_dave={voice_recv_dave.__version__}"
        )
        await interaction.response.send_message(
            f"Подключена={voice.is_connected()}, слушает={bool(voice.is_listening())}, "
            f"этап={last_stage.get(guild_id, 'неизвестно')}\n"
            f"DAVE session: exists={dave_state['session_exists']}, ready={dave_state['ready']}, "
            f"status={dave_state['status']}, участников={dave_state['participants']}, "
            f"can_encrypt={dave_state['can_encrypt']}, версия={dave_state['protocol']}, "
            f"pending={dave_state['pending_transitions']}\n"
            f"DAVE handshake: {events}\n"
            f"DAVE stack: {versions}\n"
            f"DAVE receive: ok={dave_stats['ok']}, fail={dave_stats['fail']}, "
            f"e2ee={dave_stats['e2ee']}, readers={dave_stats['readers']}, "
            f"reheal={dave_stats['reheal']}, bypass={dave_stats['bypass']}, "
            f"nouser={dave_stats['nouser']}, passthru={dave_stats['passthru']}, "
            f"undecodable={dave_stats['undecodable']}",
            ephemeral=True,
        )
        await interaction.followup.send(
            f"Уникальных отправителей PCM: {speaker_count}. "
            f"В очередях: STT={pending_stt}, ответы={pending_responses}.\n"
            f"STT: local faster-whisper-small, CPU int8, language=ru, "
            f"input=mono PCM16 16kHz, short_dropped={segmenter.dropped_short[guild_id]}\n"
            f"{summary}",
            ephemeral=True,
        )
        empty_reasons = ", ".join(f"{key.removeprefix('empty_')}={value}" for key, value in stats.items()
                                  if key.startswith("empty_") and key != "empty_pcm") or "нет"
        await interaction.followup.send(
            f"TTS provider={speech_provider}\nSTT workers={stt.worker_count}, active={stt.active_workers}, queue={pending_stt}, "
            f"latency_mean={stats['stt_latency_total_ms'] / max(1, stats['stt_finished']):.1f}ms, "
            f"latency_max={stats['stt_latency_max_ms']:.1f}ms, "
            f"queue_mean={stats['stt_queue_total_ms'] / max(1, stats['stt_finished']):.1f}ms, "
            f"queue_max={stats['stt_queue_max_ms']:.1f}ms, "
            f"throughput={stats['stt_finished'] / max(0.001, loop.time() - stats['stt_started_at']):.3f}/s",
            ephemeral=True,
        )
        await interaction.followup.send(
            f"STT: preload={stt.preload_status}, model_load={stt.preload_ms}ms, "
            f"queue_peak={stats['stt_queue_peak']}, finished={stats['stt_finished']}, "
            f"dialogue_late_stt={stats['dialogue_late_stt']}\n"
            f"Причины пустых результатов: {empty_reasons}\n{stt_summary}", ephemeral=True,
        )

    @voice_commands.command(name="testvoice", description="Проверить озвучку; расходует кредиты выбранного TTS-провайдера")
    async def nero_testvoice(interaction: discord.Interaction):
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message("Команда доступна только на сервере.", ephemeral=True)
            return
        if not interaction.user.guild_permissions.manage_guild:
            await interaction.response.send_message("Нужны права управления сервером.", ephemeral=True)
            return
        guild_id = interaction.guild.id
        voice = channels.get(guild_id)
        if not voice or not voice.is_connected():
            await interaction.response.send_message("Сначала используй /nero join.", ephemeral=True)
            return
        if guild_id in playing_guilds or guild_id in working_guilds or voice.is_playing() or not queues[guild_id].empty():
            await interaction.response.send_message("Неро сейчас отвечает. Попробуй после ответа.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        try:
            ok = await play_phrase(guild_id, "Привет! Я Неро.", generations.get(guild_id, 0))
            await interaction.followup.send(
                "Opus-пакеты отправлены в Discord. Слышимость проверь в канале." if ok else "Озвучка не удалась. Смотри /nero status.",
                ephemeral=True,
            )
        except (httpx.HTTPError, ValueError, discord.DiscordException, OSError):
            diagnostics[guild_id]["worker_failed"] += 1
            await interaction.followup.send("Ошибка озвучки. Смотри /nero status.", ephemeral=True)

    @voice_commands.command(name="testtone", description="Проверить звук Discord без AI и облачного TTS")
    async def nero_testtone(interaction: discord.Interaction):
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message("Команда доступна только на сервере.", ephemeral=True)
            return
        if not interaction.user.guild_permissions.manage_guild:
            await interaction.response.send_message("Нужны права управления сервером.", ephemeral=True)
            return
        guild_id = interaction.guild.id
        voice = channels.get(guild_id)
        if not voice or not voice.is_connected():
            await interaction.response.send_message("Сначала используй /nero join.", ephemeral=True)
            return
        if guild_id in playing_guilds or guild_id in working_guilds or voice.is_playing():
            await interaction.response.send_message("Неро сейчас отвечает. Попробуй позже.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        playing_guilds.add(guild_id)
        try:
            source = StdinOpusAudio(
                test_tone_wav(), pipe=True,
                executable=imageio_ffmpeg.get_ffmpeg_exe(),
            )
            ok = await play_audio_source(guild_id, source, generations.get(guild_id, 0))
            await interaction.followup.send(
                "Тестовый звук отправлен. Слышен ли он в канале?" if ok else
                "Тестовый звук не удалось отправить. Смотри /nero status.",
                ephemeral=True,
            )
        except (ValueError, discord.DiscordException, OSError):
            diagnostics[guild_id]["play_failed"] += 1
            await interaction.followup.send("Ошибка тестового звука. Смотри /nero status.", ephemeral=True)
        finally:
            playing_guilds.discard(guild_id)

    @voice_commands.command(name="link", description="Привязать свой Discord к локальному профилю NERO")
    async def nero_link(interaction: discord.Interaction, code: str):
        await interaction.response.defer(ephemeral=True)
        try:
            result = await post_relay(link_url, {**actor_payload(interaction.user), "code": code.strip()})
            message = ("Аккаунт найден. Проверь User ID и подтверди привязку в NERO Desktop."
                       if result.get("claimed") else "Код неверный, просрочен или уже использован. Создай новый в NERO Desktop.")
        except (httpx.HTTPError, ValueError):
            message = "NERO Desktop недоступна. Попробуй снова после подключения."
        await interaction.followup.send(message, ephemeral=True)

    @voice_commands.command(name="memory-consent", description="Включить или отключить долговременную память Discord")
    async def nero_memory_consent(interaction: discord.Interaction, enabled: bool):
        await interaction.response.defer(ephemeral=True)
        try:
            result = await post_relay(memory_consent_url, {"user_id": str(interaction.user.id), "enabled": enabled})
            if result.get("enabled") is not enabled:
                raise ValueError("consent unavailable")
            text = ("Память включена для вашего Discord-аккаунта. Сохраняются только факты по вашей команде."
                    if enabled else "Память выключена. Старые записи можно просмотреть и удалить через /nero memory.")
        except (httpx.HTTPError, ValueError):
            text = "Не удалось изменить согласие. Проверьте NERO Desktop."
        await interaction.followup.send(text, ephemeral=True)

    @voice_commands.command(name="history", description="Отдельное согласие на текстовую историю: сначала status, затем enable с confirm")
    @app_commands.describe(source="Text: текущий текстовый канал; Voice: ваш текущий голосовой канал",
                           confirm="True подтверждает прочитанные правила хранения и передачи выбранному LLM",
                           all_scopes="Только status/disable/clear: все ваши Discord-области, включая недоступные каналы")
    async def nero_history(
        interaction: discord.Interaction,
        action: Literal["status", "enable", "disable", "clear"] = "status",
        source: Literal["discord_text", "discord_voice"] = "discord_text",
        confirm: bool = False,
        all_scopes: bool = False,
    ):
        await interaction.response.defer(ephemeral=True)
        channel_id = interaction.channel_id
        if all_scopes and action == "enable":
            await interaction.followup.send("Включение разрешено только для выбранного канала: all_scopes:False.", ephemeral=True)
            return
        if source == "discord_voice" and not all_scopes:
            voice = getattr(interaction.user, "voice", None)
            channel = getattr(voice, "channel", None)
            if interaction.guild_id is None or channel is None:
                await interaction.followup.send("Для Voice войдите в нужный голосовой канал сервера. Для Text выбран текущий текстовый канал.", ephemeral=True)
                return
            channel_id = channel.id
        try:
            result = await post_relay(history_url, {**actor_payload(interaction.user),
                "server_id": str(interaction.guild_id) if interaction.guild_id else None,
                "channel_id": str(channel_id), "source": "discord_text" if all_scopes else source,
                "action": action, "confirm": confirm, "all_scopes": all_scopes})
            text = result.get("text") or "История недоступна. Согласие не подтверждено."
        except (httpx.HTTPError, ValueError):
            text = "Не удалось проверить историю. Проверьте NERO Desktop."
        await interaction.followup.send(text[:1950], ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

    @voice_commands.command(name="auto-memory", description="Отдельное согласие на автоматическое запоминание")
    async def nero_auto_memory(interaction: discord.Interaction, enabled: bool):
        await interaction.response.defer(ephemeral=True)
        try:
            result = await post_relay(automatic_memory_url, {"user_id": str(interaction.user.id), "enabled": enabled})
            if result.get("consent_required"):
                text = "Сначала включите долговременную память через /nero memory-consent."
            elif result.get("enabled") is enabled:
                text = ("Автопамять включена для вашего Discord-аккаунта. NERO может сохранять долгосрочные факты из ваших реплик."
                        if enabled else "Автопамять выключена. Сохранённые факты можно исправить или удалить через /nero memory.")
            else:
                text = "Не удалось изменить согласие. Проверьте NERO Desktop."
        except (httpx.HTTPError, ValueError):
            text = "Не удалось изменить согласие. Проверьте NERO Desktop."
        await interaction.followup.send(text, ephemeral=True)

    @voice_commands.command(name="memory", description="Личная команда памяти в области этого сервера")
    async def nero_memory(interaction: discord.Interaction, command: str):
        await interaction.response.defer(ephemeral=True)
        try:
            result = await relay({**actor_payload(interaction.user),
                                  "server_id": str(interaction.guild_id) if interaction.guild_id else None,
                                  "channel_id": str(interaction.channel_id), "source": "discord_text",
                                  "content": command[:8000], "model_id": model_id, "memory_only": True})
            text = result.get("private_text") or "Память сейчас недоступна."
        except (httpx.HTTPError, ValueError):
            text = "Память сейчас недоступна."
        await interaction.followup.send(text[:1950], ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

    @voice_commands.command(name="server-memory", description="Общие мемы, события и контекст этого сервера")
    async def nero_server_memory(
        interaction: discord.Interaction,
        action: Literal["list", "save", "edit", "delete"],
        kind: Literal["meme", "event", "community"] | None = None,
        title: str | None = None,
        summary: str | None = None,
        entry_id: int | None = None,
        public: bool = False,
        occurred_on: str | None = None,
    ):
        await interaction.response.defer(ephemeral=True)
        can_manage = interaction.permissions.manage_guild
        if interaction.guild_id is None:
            text = "Общая память доступна только на сервере."
        elif action != "list" and not can_manage:
            text = "Изменять общую память могут только участники с правом «Управлять сервером»."
        else:
            try:
                result = await post_relay(server_memory_url, {**actor_payload(interaction.user),
                    "guild_id": str(interaction.guild_id), "channel_id": str(interaction.channel_id),
                    "action": action, "can_manage": can_manage, "public": public, "kind": kind,
                    "title": title, "summary": summary, "entry_id": entry_id, "occurred_on": occurred_on})
                text = result.get("text") or "Проверьте параметры записи. Дата указывается как ГГГГ-ММ-ДД."
            except (httpx.HTTPError, ValueError):
                text = "Общая память сейчас недоступна."
        await interaction.followup.send(text[:1950], ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

    @voice_commands.command(name="episode", description="Управлять личными эпизодами или приватно продолжить тему")
    async def nero_episode(
        interaction: discord.Interaction,
        action: Literal["list", "save", "edit", "delete", "continue"],
        title: str | None = None,
        summary: str | None = None,
        entry_id: int | None = None,
    ):
        await interaction.response.defer(ephemeral=True)
        actor = {**actor_payload(interaction.user), "channel_id": str(interaction.channel_id)}
        guild_id = str(interaction.guild_id) if interaction.guild_id else None
        try:
            if action == "continue":
                if not title:
                    text = "Укажите название темы из списка личных эпизодов."
                else:
                    result = await relay({**actor, "server_id": guild_id, "source": "discord_text",
                                          "episode_topic": title, "content": f"Продолжим тему {title}.", "model_id": model_id,
                                          "personality_style": style})
                    text = result.get("private_text") or "Не удалось продолжить тему."
            else:
                result = await post_relay(episode_memory_url, {**actor, "guild_id": guild_id, "action": action,
                                          "title": title, "summary": summary, "entry_id": entry_id})
                text = result.get("text") or "Эпизод недоступен. Проверьте параметры записи."
        except (httpx.HTTPError, ValueError):
            text = "Личные эпизоды сейчас недоступны."
        await interaction.followup.send(text[:1950], ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

    tree.add_command(voice_commands)

    async def sync_guild(guild: discord.Guild):
        if guild.id in synced_guilds:
            return
        try:
            tree.copy_global_to(guild=guild)
            await tree.sync(guild=guild)
            synced_guilds.add(guild.id)
            print("SLASH_COMMANDS_READY", flush=True)
        except discord.HTTPException:
            print("SLASH_COMMANDS_SYNC_FAILED", flush=True)

    @client.event
    async def on_ready():
        nonlocal volume_reader
        if read_activation_updates and volume_reader is None:
            volume_reader = threading.Thread(target=read_volume, daemon=True)
            volume_reader.start()
        print("READY", flush=True)
        for guild in client.guilds:
            task = asyncio.create_task(sync_guild(guild))
            tasks.add(task)
            task.add_done_callback(tasks.discard)

    @client.event
    async def on_guild_join(guild: discord.Guild):
        await sync_guild(guild)

    @client.event
    async def on_voice_state_update(member: discord.Member, before: discord.VoiceState, after: discord.VoiceState):
        dialogue = dialogues.get(member.guild.id)
        if dialogue is not None and before.channel != after.channel:
            if client.user is not None and member.id == client.user.id:
                channel_epochs[member.guild.id] = channel_epochs.get(member.guild.id, 0) + 1
                segmenter.clear_guild(member.guild.id)
                dialogue.close()
            elif dialogue.owner and dialogue.owner[0] == member.id:
                dialogue.close()

    @client.event
    async def on_message(message: discord.Message):
        if message.author.bot:
            return
        content = message.content.strip()
        cmd = content.lower()
        if message.guild and cmd in {"!nero join", "!неро войти", "!nero leave", "!неро выйти"}:
            await message.channel.send("Используй slash-команды Discord: `/nero join` или `/nero leave`.")
            return
        mentioned = client.user is not None and client.user in message.mentions
        if message.guild and not mentioned:
            return
        if client.user is not None:
            content = content.replace(f"<@{client.user.id}>", "").replace(f"<@!{client.user.id}>", "").strip()
        payload = {
            "server_id": str(message.guild.id) if message.guild else None,
            "channel_id": str(message.channel.id), "source": "discord_text",
            **actor_payload(message.author),
            "content": (content or "Привет!")[:8000], "model_id": model_id,
            "personality_style": style,
        }
        try:
            result = await relay(payload)
            if result.get("status") == "ok" and result.get("private_text"):
                if message.guild or not isinstance(message.channel, discord.DMChannel):
                    notice = await deliver_private_memory(message.author.id, result["private_text"], message.author)
                    await message.channel.send(notice, mention_author=False)
                else:
                    await message.channel.send(result["private_text"][:1950], allowed_mentions=discord.AllowedMentions.none())
            elif result.get("status") == "ok" and result.get("text"):
                await message.channel.send(result["text"][:2000], mention_author=False)
            else:
                await message.channel.send("NERO сейчас недоступна.", mention_author=False)
        except (httpx.HTTPError, ValueError, discord.DiscordException):
            print("DISCORD_MESSAGE_FAILED", flush=True)

    timer = asyncio.create_task(segment_loop())
    try:
        await client.start(token)
    finally:
        timer.cancel()
        await asyncio.gather(timer, return_exceptions=True)
        for guild_id in list(channels):
            await leave_voice(guild_id)
        stt.stop()


def main() -> int:
    try:
        asyncio.run(run(read_activation_updates="NERO_ACTIVATION_VOLUME" in os.environ))
    except discord.LoginFailure:
        print("AUTH_FAILED", flush=True)
        return 3
    except discord.PrivilegedIntentsRequired:
        print("MESSAGE_CONTENT_INTENT_REQUIRED", flush=True)
        return 4
    except (discord.HTTPException, OSError):
        print("DISCORD_CONNECTION_FAILED", flush=True)
        return 5
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

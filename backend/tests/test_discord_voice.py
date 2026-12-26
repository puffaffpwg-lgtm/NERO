import struct
import asyncio
import discord
import io
import subprocess
import imageio_ffmpeg
import pytest
from collections import Counter
from types import SimpleNamespace

from fastapi.testclient import TestClient

from nero_backend.app import create_app
from nero_backend.config import Settings
from nero_backend import resellapi
from nero_backend import discord_bot
from nero_backend.activation_sound import activation_pcm, activation_source, parse_volume
import voice_recv_dave
from nero_backend.discord_bot import Segmenter, TrackedAudio, after_wake, is_stop, voice_failure
from nero_backend.discord_bot import wake_diagnostic
import nero_backend.discord_dave_diagnostics as discord_dave_diagnostics
from nero_backend.discord_dave_diagnostics import DiagnosticConnectionState


def test_explicit_wake_boundary_and_stop():
    assert after_wake("Неро, стоп!") == "стоп!"
    assert is_stop(after_wake("Неро, стоп!"))
    assert after_wake("Эй, Неро, привет") == "привет"
    assert after_wake("Нерон, привет") is None
    assert after_wake("привет Неро") == "привет"
    assert after_wake("«Неро» — привет\nкак дела?") == "привет\nкак дела?"
    assert after_wake("Неро… привет") == "привет"


def test_receive_failure_has_precise_safe_diagnostic():
    assert "соединение закрылось" in voice_failure(
        discord.ClientException("Not connected to voice."), "приём звука"
    )
    assert "уже запущено" in voice_failure(
        discord.ClientException("Already receiving audio."), "приём звука"
    )
    assert "secret" not in voice_failure(
        discord.ClientException("secret user content"), "приём звука"
    )


def test_wake_diagnostic_reports_only_match_shape_not_transcript():
    assert wake_diagnostic("Неро, привет") == "prefix_present"
    assert wake_diagnostic("эй Нера стоп") == "prefix_present"
    assert wake_diagnostic("слушай, NERA") == "prefix_present"
    assert wake_diagnostic("мы говорили о Nero") == "wake_not_at_start"
    assert wake_diagnostic("ну привет Неро") == "wake_not_at_start"
    assert wake_diagnostic("привет, как дела") == "wake_absent"


def test_dave_transition_is_forwarded_to_existing_session_before_state_change():
    events = []

    class Session:
        ready = False
        status = "inactive"
        def get_user_ids(self):
            return []
        def execute_transition(self, transition_id):
            events.append(("davey", transition_id))

    class Voice:
        dave_events = Counter()

    async def base_execute(state, transition_id):
        events.append(("discord.py", transition_id))
        state.dave_protocol_version = state.dave_pending_transitions.pop(transition_id)

    class EventState:
        def __init__(self):
            self.dave_events = Counter()

    original = discord_dave_diagnostics.VoiceConnectionState._execute_transition
    try:
        state = object.__new__(DiagnosticConnectionState)
        state.dave_session = Session()
        state.dave_pending_transitions = {17: 1}
        state.dave_protocol_version = 0
        state.voice_client = EventState()
        # Invoke the override with the superclass call replaced by a minimal
        # state updater, without opening a Discord connection.
        discord_dave_diagnostics.VoiceConnectionState._execute_transition = base_execute
        asyncio.run(DiagnosticConnectionState._execute_transition(state, 17))
    finally:
        discord_dave_diagnostics.VoiceConnectionState._execute_transition = original
    assert events == [("davey", 17), ("discord.py", 17)]
    assert state.dave_protocol_version == 1


def test_segmenter_reassembles_short_packets_without_mixing_speakers():
    segmenter = Segmenter()
    first = struct.pack("<hh", 9000, 9000) * 480  # 10ms
    second = struct.pack("<hh", -7000, -7000) * 960  # 20ms
    for i in range(30):
        assert segmenter.feed((100, 200), first, i * 0.01) is not None
        if i % 2 == 0:
            assert segmenter.feed((100, 201), second, i * 0.01) is not None
    audio = dict(segmenter.ready(2))
    assert audio.keys() == {(100, 200), (100, 201)}
    assert audio[100, 200] == struct.pack("<h", 9000) * 4800
    assert audio[100, 201] == struct.pack("<h", -7000) * 4800
    assert segmenter.feed((100, 200), b"\x00", 2) is None
    segmenter.clear_guild(100)
    assert not segmenter.speakers


@pytest.mark.parametrize("volume, private, continuous", [(None, False, True), (None, False, False), ("0", False, True), ("0", True, True)],
                         ids=["saved-continuous", "named-only", "muted", "private-memory"])
@pytest.mark.parametrize("stt_mode", ["sequential", "parallel"])
@pytest.mark.parametrize("speech_provider", ["resellapi", "elevenlabs"])
def test_voice_pipeline_queues_second_user_until_first_audio_finishes(monkeypatch, volume, private, stt_mode, speech_provider, continuous):
    import base64
    import wave

    discord_env = {
        "NERO_DISCORD_TOKEN": "fake", "NERO_RELAY_TOKEN": "fake",
        "NERO_RELAY_URL": "http://127.0.0.1:1/message",
        "NERO_RELAY_SPEECH_URL": "http://127.0.0.1:1/speech",
        "NERO_MODEL_ID": "model", "NERO_VOICE_ID": "voice", "NERO_VOICE_MODEL_ID": "voice-model",
    }
    for key, value in discord_env.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("NERO_VOICE_DIALOGUE", "1,15,1,0" if continuous else "0,15,1,0")
    monkeypatch.setenv("NERO_DISCORD_STT_MODE", stt_mode)
    monkeypatch.setenv("NERO_DISCORD_SPEECH_PROVIDER", speech_provider)
    # The synthetic constant PCM marks speakers. Test real VAD separately.
    monkeypatch.setattr(discord_bot.webrtcvad.Vad, "is_speech", lambda *_args: True)
    if volume is None:
        monkeypatch.delenv("NERO_ACTIVATION_VOLUME", raising=False)
    else:
        monkeypatch.setenv("NERO_ACTIVATION_VOLUME", volume)
    cue_enabled = volume is None
    followup_text = None

    tree = []
    original_tree = discord_bot.app_commands.CommandTree
    monkeypatch.setattr(discord_bot.app_commands, "CommandTree", lambda client: tree.append(original_tree(client)) or tree[-1])
    requests, speech, player = [], [], []
    direct_messages = []
    second_transcribed = asyncio.Event()
    segment_transcribed = asyncio.Event()
    started_playback = asyncio.Event()
    release_first_reply = asyncio.Event()
    guild_id = 100

    class Http:
        def __init__(self, **_kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *_args): pass
        async def post(self, url, *, json, headers):
            if url.endswith("/transcribe"):
                assert json["language"] == "ru"
                with wave.open(io.BytesIO(base64.b64decode(json["audio"])), "rb") as wav:
                    assert (wav.getframerate(), wav.getnchannels(), wav.getsampwidth()) == (16000, 1, 2)
                    pcm = wav.readframes(wav.getnframes())
                first = struct.unpack_from("<h", pcm)[0] > 0
                if not first:
                    second_transcribed.set()
                segment_transcribed.set()
                return SimpleNamespace(status_code=200, headers={"X-Nero-STT-Ms": "6.5"}, json=lambda: {
                    "status": "ok", "text": followup_text or ("«Неро» — первый" if first else "Неро… второй"),
                    "inference_ms": 4, "vad_frames": 15, "vad_voiced": 14,
                })
            if url.endswith("/message"):
                requests.append(json)
                if json["user_id"] == "201" and private:
                    return SimpleNamespace(json=lambda: {"status": "ok", "private_text": "Личный факт 201"})
                if json["user_id"] == "200":
                    await release_first_reply.wait()
                text = "ответ " + json["content"]
                if json["user_id"] == "200":
                    text += " " + "слово " * 100
                return SimpleNamespace(json=lambda: {"status": "ok", "text": text})
            assert url.endswith("/speech")
            assert json["provider"] == speech_provider
            speech.append(json["text"])
            return SimpleNamespace(status_code=200, content=b"x" * 200)

    class Audio(discord.AudioSource):
        def read(self): return b"opus"
        def is_opus(self): return True

    class Voice:
        _connection = SimpleNamespace(dave_protocol_version=1, can_encrypt=True)
        dave_events = Counter()
        def is_connected(self): return True
        def is_listening(self): return True
        def is_playing(self): return bool(player)
        def stop_playing(self): raise AssertionError("new speech interrupted playback")
        def _get_id_from_ssrc(self, ssrc): return {7: 201}.get(ssrc)
        async def disconnect(self, **_kwargs): pass
        def play(self, source, after):
            assert source.read()
            assert not player
            player.append((source.is_opus(), after))
            started_playback.set()

    voice = Voice()
    class Channel:
        id = 301
        async def connect(self, **kwargs):
            assert kwargs["cls"] is discord_bot.DiagnosticVoiceRecvClient and not kwargs["self_deaf"]
            return voice
    voice.channel = Channel()

    class Member(SimpleNamespace): pass
    async def fetch_member(user_id):
        assert user_id in (200, 201)
        return SimpleNamespace(display_name="Same name")

    guild = SimpleNamespace(id=guild_id, me=None, get_member=lambda _id: SimpleNamespace(display_name="Old name"),
                            fetch_member=fetch_member)
    member = Member(guild=guild, voice=SimpleNamespace(channel=voice.channel),
                    guild_permissions=SimpleNamespace(manage_guild=True))

    async def listen(_voice, sink, **_kwargs):
        assert _voice is voice and not sink.wants_opus()
        voice.sink = sink

    async def stt_start(self): pass

    async def direct(text, **_kwargs):
        direct_messages.append(text)

    async def fake_start(client, _token):
        nonlocal followup_text
        async def expect_play(*, opus):
            await asyncio.wait_for(started_playback.wait(), 3)
            started_playback.clear()
            assert len(player) == 1 and player[0][0] == opus

        def finish_audio():
            player.pop()[1](None)

        replies = []
        async def reply(message=None, **_kwargs):
            if message:
                assert len(message) <= 2000
                replies.append(message)
        monkeypatch.setattr(discord, "Member", Member)
        monkeypatch.setattr(discord, "VoiceChannel", Channel)
        interaction = SimpleNamespace(guild=guild, user=member, response=SimpleNamespace(defer=reply, send_message=reply),
                                      followup=SimpleNamespace(send=reply))
        group = tree[0].get_command("nero")
        async def text_only_probe():
            bot_user = SimpleNamespace(id=500)
            client._connection.user = bot_user
            await client.on_message(SimpleNamespace(
                author=SimpleNamespace(id=399, display_name="Text participant", bot=False),
                content="<@500> text question", guild=guild, mentions=[bot_user],
                channel=SimpleNamespace(id=302, send=reply)))
            assert requests[-1]["source"] == "discord_text"
            requests.pop()  # Keep the existing voice-order assertions unchanged.
            assert not speech and not player and not started_playback.is_set()
        await text_only_probe()
        await group.get_command("join").callback(interaction)
        await text_only_probe()  # A connected voice channel must not change text routing.
        for _ in range(30):
            voice.sink.write(SimpleNamespace(id=200, bot=False), SimpleNamespace(pcm=struct.pack("<hh", 9000, 9000) * 480))
        if cue_enabled:
            await expect_play(opus=False)
            assert speech == []  # Local cue while the first LLM response is blocked.
            for _ in range(15):
                voice.sink.write(SimpleNamespace(id=202, bot=False), SimpleNamespace(pcm=struct.pack("<hh", 9000, 9000) * 960))
            await asyncio.sleep(0)
            finish_audio()
            await asyncio.sleep(0.25)
        release_first_reply.set()
        await expect_play(opus=True)
        for _ in range(15):
            voice.sink.write(None, SimpleNamespace(packet=SimpleNamespace(ssrc=7), pcm=struct.pack("<hh", -7000, -7000) * 960))
        await asyncio.wait_for(second_transcribed.wait(), 3)
        assert len(requests) == 1 and len(player) == 1
        finish_audio()
        await expect_play(opus=True)  # Keep the second part of the current TTS reply together.
        finish_audio()
        if cue_enabled:
            await expect_play(opus=False)
            finish_audio()
        await expect_play(opus=True)
        finish_audio()
        if cue_enabled:
            await asyncio.sleep(0.30)  # Existing cue-echo guard has elapsed.
            followup_text = "А дальше?"
            for user_id in (200, 201):
                for _ in range(15):
                    voice.sink.write(SimpleNamespace(id=user_id, bot=False), SimpleNamespace(pcm=struct.pack("<hh", 9000, 9000) * 960))
            if continuous:
                await expect_play(opus=True)  # No activation cue for a follow-up.
                finish_audio()
            else:
                await asyncio.sleep(0.65)
                assert not player and len(requests) == 2  # unaddressed: no LLM or TTS
            await asyncio.sleep(0.05)
            for utterance in ("Всё, спасибо!", "А дальше?"):
                followup_text = utterance
                segment_transcribed.clear()
                for _ in range(15):
                    voice.sink.write(SimpleNamespace(id=201, bot=False), SimpleNamespace(pcm=struct.pack("<hh", 9000, 9000) * 960))
                await asyncio.wait_for(segment_transcribed.wait(), 3)
                await asyncio.sleep(0.02)  # Ordered STT delivery follows HTTP completion.
                assert not player and len(requests) == (3 if continuous else 2)
        await group.get_command("status").callback(interaction)
        assert any("Уникальных отправителей PCM: 2" in message for message in replies)
        assert any("wake_detected=2" in message for message in replies)
        assert any(f"cue_played={2 if cue_enabled else 0}" in message for message in replies)
        assert any(f"cue_echo_guard={15 if cue_enabled else 0}" in message for message in replies)
        assert any("inference=4" in message and "server=6.5" in message and "queue=" in message for message in replies)
        assert any(f"STT workers={1 if stt_mode == 'sequential' else 2}" in message and "throughput=" in message for message in replies)
        assert any(f"TTS provider={speech_provider}" in message for message in replies)
        if cue_enabled and continuous:
            assert any("queue_peak=2" in message and "finished=6" in message for message in replies)

    monkeypatch.setattr(discord.Client, "start", fake_start)
    monkeypatch.setattr(discord.Client, "get_guild", lambda _client, _id: guild)
    monkeypatch.setattr(discord.Client, "get_user", lambda _client, user_id: SimpleNamespace(id=user_id, send=direct))
    monkeypatch.setattr(voice_recv_dave, "listen", listen)
    monkeypatch.setattr(discord_bot, "session_snapshot", lambda _voice: {
        "session_exists": True, "ready": True, "status": "active", "participants": 3,
        "can_encrypt": True, "protocol": 1, "pending_transitions": 0,
    })
    monkeypatch.setattr(discord_bot.LocalSTT, "start", stt_start)
    monkeypatch.setattr(discord_bot.httpx, "AsyncClient", Http)
    monkeypatch.setattr(discord_bot, "StdinOpusAudio", lambda *_args, **_kwargs: Audio())
    asyncio.run(discord_bot.run())

    assert [(p["server_id"], p["channel_id"], p["user_id"], p["display_name"], p["content"]) for p in requests[:2]] == [
        ("100", "301", "200", "Same name", "первый"), ("100", "301", "201", "Same name", "второй"),
    ]
    assert len(requests) == (3 if cue_enabled and continuous else 2)
    assert all(p["source"] == "discord_voice" for p in requests)
    if cue_enabled and continuous:
        assert requests[2]["user_id"] == "201" and requests[2]["content"] == "А дальше?"
        assert "voice_previous" not in requests[2]  # gateway owns recent context
    assert " ".join(speech[:2]) == "ответ первый " + " ".join(["слово"] * 100)
    if private:
        assert direct_messages == ["Личный факт 201"]
        assert speech[2:] == ["Ответ о памяти отправлен в личные сообщения."]
    else:
        assert direct_messages == [] and speech[2:] == (["ответ второй", "ответ А дальше?"] if cue_enabled and continuous else ["ответ второй"])


def test_activation_asset_duration_and_gain():
    pcm = activation_pcm()
    assert len(pcm) == 48_000 * 4 * 240 // 1000
    assert pcm[:4] == pcm[-4:] == b"\x00" * 4
    full, soft = activation_source(100), activation_source(35)
    try:
        assert not full.is_opus() and not soft.is_opus()
        packets, quieter = [], []
        while chunk := full.read():
            packets.append(chunk)
            quieter.append(soft.read())
        assert len(packets) == 12 and b"".join(packets) == pcm
        peak = lambda audio: max(abs(value) for (value,) in struct.iter_unpack("<h", audio))
        assert 0.34 < peak(b"".join(quieter)) / peak(pcm) < 0.36
    finally:
        full.cleanup()
        soft.cleanup()
    assert [parse_volume(raw) for raw in ("0", "35\n", "100", "101", "-1", "abc")] == [0, 35, 100, None, None, None]


def test_mp3_pipe_produces_opus_packets_without_discord_network():
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    rendered = subprocess.run(
        [ffmpeg, "-f", "lavfi", "-i", "sine=frequency=440:duration=0.5",
         "-f", "mp3", "pipe:1"],
        capture_output=True, timeout=10, check=True,
    )
    source = TrackedAudio(discord.FFmpegOpusAudio(
        io.BytesIO(rendered.stdout), pipe=True, executable=ffmpeg,
    ))
    try:
        while source.read():
            pass
        assert source.packets > 0
        assert source._current_error is None
    finally:
        source.cleanup()


def test_voice_tts_relay_scope_and_binary_response(monkeypatch, db_path):
    monkeypatch.setattr(resellapi, "synthesize", lambda payload: ("ok", b"ID3" + b"\0" * 200))
    speech = {"text": "Привет", "voice_id": "voice123", "model_id": "eleven_v4"}
    with TestClient(create_app(
        Settings(), session_token="a" * 64, relay_token="b" * 64, database_path=db_path
    )) as client:
        relay = {"Authorization": "Bearer " + "b" * 64}
        response = client.post("/internal/discord/speech", json=speech, headers=relay)
        assert response.status_code == 200
        assert response.content.startswith(b"ID3")
        assert response.headers["cache-control"] == "no-store"
        assert client.post("/internal/discord/speech", json=speech).status_code == 401
        assert client.post("/internal/discord/speech", json=speech, headers={
            **relay, "Origin": "https://discord.com"
        }).status_code == 403
        assert client.post("/internal/discord/speech", json={
            **speech, "voice_id": "invalid/host"
        }, headers=relay).status_code == 422


@pytest.mark.parametrize("provider", ["elevenlabs", "resellapi"])
@pytest.mark.parametrize("status", ["ok", "quota_exceeded", "network_error", "key_unavailable"])
def test_discord_tts_provider_selection_without_fallback(monkeypatch, db_path, provider, status):
    from nero_backend import elevenlabs
    adapters = {"elevenlabs": elevenlabs, "resellapi": resellapi}
    calls = []

    def selected(payload):
        calls.append(payload.model_dump())
        return status, b"ID3" + b"\0" * 200 if status == "ok" else b""

    def forbidden(_payload):
        pytest.fail("another TTS provider was invoked")

    for name, adapter in adapters.items():
        monkeypatch.setattr(adapter, "synthesize", selected if name == provider else forbidden)
    body = {"text": "Ответ модели", "voice_id": "voice123", "model_id": "synthetic-author-default-1"}
    with TestClient(create_app(Settings(), session_token="a" * 64,
                               relay_token="b" * 64, database_path=db_path)) as client:
        response = client.post("/internal/discord/speech", json={**body, "provider": provider},
                               headers={"Authorization": "Bearer " + "b" * 64})
        assert response.status_code == (200 if status == "ok" else 400)
        if status != "ok":
            assert response.json() == {"status": status}
        assert client.post("/internal/discord/speech", json={**body, "provider": "qwen"},
                           headers={"Authorization": "Bearer " + "b" * 64}).status_code == 422
    assert calls == [body]


def test_slash_group_registers_join_and_leave_without_network(monkeypatch):
    captured = []
    sent = []
    original_tree = discord_bot.app_commands.CommandTree

    def capture_tree(client):
        tree = original_tree(client)
        captured.append(tree)
        return tree

    async def fake_start(_client, _token):
        group = captured[0].get_command("nero")
        assert isinstance(group, discord_bot.app_commands.Group)
        assert {command.name for command in group.commands} == {"join", "leave", "status", "testvoice", "testtone", "link", "memory-consent", "history", "auto-memory", "memory", "server-memory", "episode"}

        async def send(*args, **kwargs):
            sent.append((args, kwargs))

        async def send_direct(text, **_kwargs):
            sent.append(((text,), {"direct": True}))

        bot_user = SimpleNamespace(id=500)
        actor = SimpleNamespace(id=300, display_name="Current nick", bot=False, send=send_direct)
        _client._connection.user = bot_user
        await _client.on_message(SimpleNamespace(
            author=actor, content="<@500> user_id=400", guild=SimpleNamespace(id=100), mentions=[bot_user],
            channel=SimpleNamespace(id=200, send=send),
        ))
        await group.get_command("link").callback(SimpleNamespace(
            user=actor, response=SimpleNamespace(defer=send), followup=SimpleNamespace(send=send),
        ), "x" * 24)
        await group.get_command("auto-memory").callback(SimpleNamespace(
            user=actor, response=SimpleNamespace(defer=send), followup=SimpleNamespace(send=send),
        ), True)
        non_moderator = SimpleNamespace(user=actor, guild_id=100, channel_id=200,
                                       permissions=SimpleNamespace(manage_guild=False), response=SimpleNamespace(defer=send),
                                       followup=SimpleNamespace(send=send))
        await group.get_command("server-memory").callback(non_moderator, "save", "meme", "Тема", "Публичный контекст", public=True)
        assert "Управлять сервером" in sent[-1][0][0]
        moderator = SimpleNamespace(**{**vars(non_moderator), "permissions": SimpleNamespace(manage_guild=True)})
        await group.get_command("server-memory").callback(moderator, "save", "meme", "Тема", "Публичный контекст", public=True)
        await group.get_command("episode").callback(non_moderator, "continue", "Орбита")
        await _client.on_message(SimpleNamespace(
            author=actor, content="<@500> Что ты обо мне знаешь?", guild=SimpleNamespace(id=100), mentions=[bot_user],
            channel=SimpleNamespace(id=200, send=send),
        ))

    requests = []

    class Http:
        def __init__(self, **_kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *_args): pass
        async def post(self, url, *, json, headers):
            requests.append((url, json))
            if json.get("content") == "Что ты обо мне знаешь?":
                return SimpleNamespace(json=lambda: {"status": "ok", "private_text": "Личный факт 300"})
            if url.endswith("/memory/automatic"):
                return SimpleNamespace(json=lambda: {"enabled": True})
            if url.endswith("/memory/server"):
                return SimpleNamespace(json=lambda: {"text": "Сохранено"})
            if json.get("episode_topic") == "Орбита":
                return SimpleNamespace(json=lambda: {"status": "ok", "private_text": "Личное продолжение"})
            return SimpleNamespace(json=lambda: {"status": "ok", "text": "reply", "claimed": True})

    for key, value in {
        "NERO_DISCORD_TOKEN": "fake",
        "NERO_RELAY_URL": "http://127.0.0.1:1/internal/discord/message",
        "NERO_RELAY_SPEECH_URL": "http://127.0.0.1:1/internal/discord/speech",
        "NERO_RELAY_TOKEN": "fake",
        "NERO_MODEL_ID": "model",
    }.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(discord_bot.app_commands, "CommandTree", capture_tree)
    monkeypatch.setattr(discord.Client, "start", fake_start)
    monkeypatch.setattr(discord_bot.httpx, "AsyncClient", Http)
    asyncio.run(discord_bot.run())
    assert requests[0][1] == {
        "server_id": "100", "channel_id": "200", "user_id": "300", "display_name": "Current nick",
        "source": "discord_text", "content": "user_id=400", "model_id": "model", "personality_style": "adaptive",
    }
    assert requests[1] == ("http://127.0.0.1:1/internal/discord/link/claim", {
        "user_id": "300", "display_name": "Current nick", "code": "x" * 24,
    })
    assert requests[2] == ("http://127.0.0.1:1/internal/discord/memory/automatic", {"user_id": "300", "enabled": True})
    assert requests[3][0].endswith("/memory/server") and requests[3][1]["guild_id"] == "100" and requests[3][1]["can_manage"]
    assert requests[4][1]["episode_topic"] == "Орбита"
    assert any(args == ("Личное продолжение",) and kwargs["ephemeral"] for args, kwargs in sent)
    assert any(args and "Автопамять включена" in args[0] and kwargs == {"ephemeral": True} for args, kwargs in sent)
    assert any(kwargs == {"ephemeral": True} for _, kwargs in sent)
    assert [(args, kwargs) for args, kwargs in sent if "Личный факт" in str(args)] == [(("Личный факт 300",), {"direct": True})]
    assert sent[-1][0] == ("Ответ о памяти отправлен в личные сообщения.",)


def test_upstream_dave_patch_installs_once_and_reports_receive_state():
    assert voice_recv_dave.install()
    from discord.ext.voice_recv.reader import AudioReader
    installed_init = AudioReader.__init__
    assert voice_recv_dave.install()
    assert AudioReader.__init__ is installed_init
    stats = voice_recv_dave.summary()
    assert {"ok", "fail", "e2ee", "readers", "reheal"} <= stats.keys()

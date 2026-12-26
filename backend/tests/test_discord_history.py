"""B2 synthetic SQLite/HTTP/slash entry points. No network, keys or audio."""
import asyncio
import sqlite3
from types import SimpleNamespace

import discord
import pytest
from fastapi.testclient import TestClient

from nero_backend import provider, discord_bot, discord_history
from nero_backend.storage import MessageStore
from test_social_memory import make_app, DESKTOP, RELAY
from test_context_stage_a import BODY

URL = "/internal/discord/history"
SCOPE = ("discord_text", "100", "200", "300")


def manage(client, action="status", **changes):
    body = {k: BODY[k] for k in ("source", "server_id", "channel_id", "user_id", "display_name")}
    return client.post(URL, headers=RELAY, json={**body, "source": "discord_text", "action": action, **changes})


def send(client, content="Для маяка выбрали медный купол", **changes):
    return client.post("/internal/discord/message", headers=RELAY,
                       json={**BODY, "source": "discord_text", "content": content, **changes})


@pytest.fixture
def calls(monkeypatch):
    captured = []
    monkeypatch.setattr(provider, "chat", lambda p: captured.append(p) or {"status": "ok", "text": "Я поняла выбор."})
    return captured


def test_synthetic_baseline_migration_idempotent_default_off_preserves_existing(db_path):
    store = MessageStore(db_path)
    store.initialize()
    store.append([{"role": "user", "content": "Desktop"}])
    store.upsert_memory("preference", "favorite_color", "синий")
    store.set_discord_memory_consent("300", True)
    with sqlite3.connect(db_path) as db:
        db.execute("DROP TABLE discord_history_consent")
        db.execute("DROP TABLE discord_history_pairs")
    store.initialize()
    store.initialize()
    assert store.discord_history_state(SCOPE) == (False, 0)
    assert store.discord_memory_consent("300")
    assert store.memories()[0]["value"] == "синий"
    assert store.recent()[0]["content"] == "Desktop"
    assert not store.append_discord_pair(SCOPE, "маяк", "поняла", 0)
    assert not store.discord_history_pairs(SCOPE)


def test_explicit_confirmation_auth_and_independent_fact_consent(db_path, calls):
    with TestClient(make_app(db_path)) as client:
        store = client.app.state.store
        store.set_discord_memory_consent("300", True)
        assert send(client).json()["status"] == "ok"
        assert manage(client).json()["pairs"] == 0
        denied = manage(client, "enable").json()
        assert not denied["enabled"] and denied["confirmation_required"]
        assert "confirm:True" in denied["text"] and "LLM" in denied["text"]
        assert len(denied["text"]) <= 1950
        assert send(client).json()["status"] == "ok"
        assert manage(client).json()["pairs"] == 0
        enabled = manage(client, "enable", confirm=True).json()
        assert enabled["enabled"]
        send(client)
        assert manage(client).json()["pairs"] == 1
        assert store.discord_memory_consent("300")
        for headers in ({}, DESKTOP, {**RELAY, "Origin": "https://discord.com"}):
            assert client.post(URL, headers=headers, json={}).status_code in (401, 403)
        assert manage(client, source="desktop").status_code == 422
        assert manage(client, source="discord_voice", server_id="dm").status_code == 422
        assert manage(client, user_id="invalid").status_code == 422


@pytest.mark.parametrize("source", ["discord_text", "discord_voice"])
def test_restart_retrieval_exact_scope_disable_and_reenable(db_path, calls, source):
    original = "Для маяка выбрали медный купол"
    with TestClient(make_app(db_path)) as client:
        assert manage(client, "enable", source=source, confirm=True).json()["enabled"]
        assert not client.app.state.store.discord_memory_consent("300")
        assert send(client, original, source=source).json()["status"] == "ok"
    with TestClient(make_app(db_path)) as client:
        send(client, "Продолжим маяк", source=source)
        assert original in [m.content for m in calls[-1].messages]
        for changes in ({"user_id": "301"}, {"channel_id": "201"}, {"server_id": "101"},
                        {"source": "discord_voice" if source == "discord_text" else "discord_text"}):
            send(client, "маяк", **{"source": source, **changes})
            assert original not in [m.content for m in calls[-1].messages]
        manage(client, "disable", source=source)
        assert not client.app.state.recent_context.scopes.get((source, "100", "200", "300", False))
        send(client, "маяк", source=source)
        assert original not in [m.content for m in calls[-1].messages]
        manage(client, "enable", source=source, confirm=True)
        send(client, "маяк", source=source)
        assert original in [m.content for m in calls[-1].messages]


def test_clear_only_own_exact_scope_and_ram_not_desktop_or_facts(db_path, calls):
    with TestClient(make_app(db_path)) as client:
        store = client.app.state.store
        store.append([{"role": "user", "content": "Desktop kept"}])
        store.upsert_memory("preference", "favorite_color", "синий")
        scopes = [{}, {"user_id": "301"}, {"channel_id": "201"}, {"server_id": "101"}, {"source": "discord_voice"}]
        for changes in scopes:
            manage(client, "enable", confirm=True, **changes)
            send(client, **changes)
        cleared = manage(client, "clear").json()
        assert not cleared["enabled"] and cleared["pairs"] == 0
        assert not store.discord_history_pairs(SCOPE)
        assert not client.app.state.recent_context.scopes.get(("discord_text", "100", "200", "300", False))
        for changes in scopes[1:]:
            assert manage(client, **changes).json()["pairs"] == 1
        assert len(client.app.state.recent_context.scopes) == 4
        assert store.recent()[0]["content"] == "Desktop kept" and store.memories()[0]["value"] == "синий"
    with TestClient(make_app(db_path)) as client:
        send(client, "маяк")
        assert "Для маяка выбрали медный купол" not in [m.content for m in calls[-1].messages]


def test_dm_text_scope_normalizes_none_without_crossing_guild_or_channel(db_path, calls):
    with TestClient(make_app(db_path)) as client:
        manage(client, "enable", confirm=True, server_id=None)
        send(client, server_id="dm")
    with TestClient(make_app(db_path)) as client:
        send(client, "маяк", server_id=None)
        assert "Для маяка выбрали медный купол" in [m.content for m in calls[-1].messages]
        send(client, "маяк", server_id="dm", channel_id="201")
        assert "Для маяка выбрали медный купол" not in [m.content for m in calls[-1].messages]
        send(client, "маяк", server_id="100")
        assert "Для маяка выбрали медный купол" not in [m.content for m in calls[-1].messages]


def test_account_disable_clear_from_dm_for_inaccessible_scopes_is_owner_only(db_path, calls):
    with TestClient(make_app(db_path)) as client:
        store = client.app.state.store
        store.append([{"role": "user", "content": "Desktop kept"}])
        store.upsert_memory("context", "project", "маяк")
        own = [{}, {"source": "discord_voice", "channel_id": "900"}, {"server_id": "101"}]
        for changes in [*own, {"user_id": "301"}]:
            manage(client, "enable", confirm=True, **changes)
            send(client, **changes)
        assert manage(client, "enable", confirm=True, all_scopes=True).status_code == 422
        disabled = manage(client, "disable", all_scopes=True, server_id=None, channel_id="999").json()
        assert not disabled["enabled"] and disabled["pairs"] == 3
        assert not any(scope[3] == "300" for scope in client.app.state.recent_context.scopes)
        for changes in own:
            assert not manage(client, **changes).json()["enabled"]
        assert manage(client, user_id="301").json()["enabled"]
        cleared = manage(client, "clear", all_scopes=True, server_id=None, channel_id="999").json()
        assert not cleared["enabled"] and cleared["pairs"] == 0
        assert manage(client, user_id="301").json()["pairs"] == 1
        assert store.recent()[0]["content"] == "Desktop kept" and store.memories()[0]["value"] == "маяк"


@pytest.mark.parametrize("opt_in", [False, True])
def test_account_clear_revokes_inflight_even_before_any_scope_consent(db_path, monkeypatch, opt_in):
    with TestClient(make_app(db_path)) as client:
        if opt_in:
            manage(client, "enable", confirm=True)
        def delayed_reply(payload):
            manage(client, "clear", all_scopes=True, server_id=None, channel_id="999")
            return {"status": "ok", "text": "Я поняла."}
        monkeypatch.setattr(provider, "chat", delayed_reply)
        assert send(client).json()["status"] == "ok"
        assert manage(client, all_scopes=True).json()["pairs"] == 0
        assert not client.app.state.recent_context.scopes


@pytest.mark.parametrize("content", ["Запомни, что мой любимый цвет — синий", "/nero history", "мой пароль sk_abcdefghijk",
                                     "меня зовут Синтетик", "его имя Синтетик", "Личный эпизод маяка", "мой диагноз", "мой user_id=300",
                                     "Неро, /nero history", "не сохраняй это", "My name is Synthetic"])
def test_private_sensitive_commands_never_persist(db_path, calls, content):
    with TestClient(make_app(db_path)) as client:
        manage(client, "enable", confirm=True)
        send(client, content)
        assert manage(client).json()["pairs"] == 0


def test_private_episodes_memory_only_unsafe_reply_and_errors_not_saved(db_path, monkeypatch):
    with TestClient(make_app(db_path)) as client:
        manage(client, "enable", confirm=True)
        store = client.app.state.store
        store.set_discord_memory_consent("300", True)
        client.post("/internal/discord/memory/episodes", headers=RELAY, json={
            "user_id": "300", "display_name": "Synthetic", "guild_id": "100", "channel_id": "200",
            "action": "save", "title": "Орбита", "summary": "Решено выбрать медный купол."})
        monkeypatch.setattr(provider, "chat", lambda p: {"status": "ok", "text": "Я поняла."})
        assert send(client, "Продолжим Орбиту", episode_topic="Орбита").json().get("private_text")
        assert send(client, "маяк", memory_only=True).json().get("private_text")
        monkeypatch.setattr(provider, "chat", lambda p: {"status": "provider_error"})
        assert send(client).json()["status"] == "provider_error"
        monkeypatch.setattr(provider, "chat", lambda p: {"status": "ok", "text": "мой пароль sk_abcdefghijk"})
        send(client)
        assert manage(client).json()["pairs"] == 0


@pytest.mark.parametrize("action", ["disable", "clear"])
def test_revocation_during_model_call_cannot_repopulate_disk_or_ram(db_path, monkeypatch, action):
    with TestClient(make_app(db_path)) as client:
        manage(client, "enable", confirm=True)
        def delayed_reply(payload):
            manage(client, action)
            manage(client, "enable", confirm=True)
            return {"status": "ok", "text": "Я поняла."}
        monkeypatch.setattr(provider, "chat", delayed_reply)
        assert send(client).json()["status"] == "ok"
        assert manage(client).json()["pairs"] == 0
        assert not client.app.state.recent_context.scopes


def test_retention_and_caps_apply_only_to_transcripts(db_path, monkeypatch):
    assert (discord_history.DAYS, discord_history.SCOPE_PAIRS, discord_history.USER_PAIRS) == (30, 200, 2000)
    monkeypatch.setattr(discord_history, "SCOPE_PAIRS", 3)
    monkeypatch.setattr(discord_history, "USER_PAIRS", 4)
    store = MessageStore(db_path)
    store.initialize()
    store.upsert_memory("context", "project", "маяк")
    for channel in ("200", "201"):
        scope = ("discord_text", "100", channel, "300")
        state = store.manage_discord_history(scope, "enable", confirmed=True)
        for i in range(5):
            assert store.append_discord_pair(scope, f"маяк {i}", "поняла", state["revision"])
    assert len(store.discord_history_pairs(SCOPE)) == 1
    assert len(store.discord_history_pairs(("discord_text", "100", "201", "300"))) == 3
    other = ("discord_text", "100", "200", "301")
    revision = store.manage_discord_history(other, "enable", confirmed=True)["revision"]
    store.append_discord_pair(other, "сосновый маяк", "поняла", revision)
    with sqlite3.connect(db_path) as db:
        db.execute("UPDATE discord_history_pairs SET created_at=unixepoch()-31*86400 WHERE user_id='300'")
    assert not store.discord_history_pairs(SCOPE)  # Excluded before cleanup.
    store.initialize()  # Startup physically expires old transcripts.
    assert store.memories()[0]["value"] == "маяк"
    assert len(store.discord_history_pairs(other)) == 1
    assert not store.append_discord_pair(other, "x" * 8000, "y" * 8000, revision)
    with pytest.raises(ValueError):
        store.discord_history_pairs(("desktop", "100", "200", "301"))


def test_real_slash_and_addressed_text_entrypoint_ephemeral_no_tts(monkeypatch, db_path, calls):
    trees, sent, requests = [], [], []
    original_tree = discord_bot.app_commands.CommandTree
    monkeypatch.setattr(discord_bot.app_commands, "CommandTree", lambda c: trees.append(original_tree(c)) or trees[-1])
    with TestClient(make_app(db_path)) as http_client:
        class Http:
            fail = False
            def __init__(self, **kwargs): pass
            async def __aenter__(self): return self
            async def __aexit__(self, *args): pass
            async def post(self, url, *, json, headers):
                if self.fail:
                    raise discord_bot.httpx.ConnectError("synthetic unavailable")
                path = "/internal/discord/" + url.rsplit("/", 1)[-1]
                requests.append((path, json))
                assert path in (URL, "/internal/discord/message")  # No speech/TTS or provider call from slash.
                response = http_client.post(path, headers=RELAY, json=json)
                assert response.status_code == 200
                return SimpleNamespace(json=response.json)

        async def fake_start(client, token):
            async def reply(*args, **kwargs): sent.append((args, kwargs))
            actor = SimpleNamespace(id=300, display_name="Synthetic", bot=False, voice=SimpleNamespace(channel=SimpleNamespace(id=900)))
            interaction = SimpleNamespace(user=actor, guild_id=100, channel_id=200,
                response=SimpleNamespace(defer=reply), followup=SimpleNamespace(send=reply))
            command = trees[0].get_command("nero").get_command("history")
            for action, confirm in (("status", False), ("enable", False), ("enable", True)):
                await command.callback(interaction, action, "discord_text", confirm)
            assert not calls
            assert all(kwargs.get("ephemeral") for _, kwargs in sent)
            bot = SimpleNamespace(id=500)
            client._connection.user = bot
            message = SimpleNamespace(author=actor, content="неадресованный текст", guild=SimpleNamespace(id=100),
                                      mentions=[], channel=SimpleNamespace(id=200, send=reply))
            before = len(requests)
            await client.on_message(message)
            assert len(requests) == before
            message.content, message.mentions = "<@500> Для маяка выбрали медный купол", [bot]
            await client.on_message(message)
            assert manage(http_client).json()["pairs"] == 1
            for action in ("status", "enable", "disable", "clear"):
                await command.callback(interaction, action, "discord_voice", True)
                assert requests[-1][1]["channel_id"] == "900"
                assert requests[-1][1]["user_id"] == "300"
            actor.voice = None
            before = len(requests)
            await command.callback(interaction, "enable", "discord_voice", True)
            assert len(requests) == before and sent[-1][1]["ephemeral"]
            await command.callback(interaction, "clear", "discord_text", False)
            assert manage(http_client).json()["pairs"] == 0
            await command.callback(interaction, "clear", "discord_voice", False, True)
            assert requests[-1][1]["all_scopes"] and requests[-1][1]["source"] == "discord_text"
            before = len(requests)
            await command.callback(interaction, "enable", "discord_text", True, True)
            assert len(requests) == before and sent[-1][1]["ephemeral"]
            Http.fail = True
            await command.callback(interaction, "enable", "discord_text", True)
            assert "Не удалось" in sent[-1][0][0] and sent[-1][1]["ephemeral"]

        for key, value in {"NERO_DISCORD_TOKEN": "fake", "NERO_RELAY_URL": "http://127.0.0.1:1/internal/discord/message",
                           "NERO_RELAY_SPEECH_URL": "http://127.0.0.1:1/internal/discord/speech", "NERO_RELAY_TOKEN": "fake", "NERO_MODEL_ID": "model"}.items():
            monkeypatch.setenv(key, value)
        monkeypatch.setattr(discord.Client, "start", fake_start)
        monkeypatch.setattr(discord_bot.httpx, "AsyncClient", Http)
        asyncio.run(discord_bot.run())
    assert len(calls) == 1

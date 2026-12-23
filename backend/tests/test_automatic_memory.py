import json

import httpx
import pytest
from fastapi.testclient import TestClient

from nero_backend import provider
from nero_backend.automatic_memory import split_reply
from nero_backend.app import create_app
from nero_backend.config import Settings


DESKTOP = {"Authorization": "Bearer " + "a" * 64}
RELAY = {"Authorization": "Bearer " + "b" * 64}
AUTO = "/internal/memory/automatic"
DISCORD_AUTO = "/internal/discord/memory/automatic"


def app(db_path):
    return create_app(Settings(), session_token="a" * 64, relay_token="b" * 64, database_path=db_path)


def candidate(fact, category="identity", **overrides):
    return {"fact": fact, "category": category, "source": "current_user_turn", "confidence": 0.96, **overrides}


def envelope(*items):
    return "Обычный ответ.\n<<<NERO_MEMORY_V1>>>\n" + json.dumps({"candidates": items}, ensure_ascii=False) + "\n<<<END_NERO_MEMORY>>>"


def desktop(client, text, *, model="starimg", history=()):
    return client.post("/internal/provider/chat", headers=DESKTOP, json={
        "provider": model, "model_id": "test-model",
        "messages": [*history, {"role": "user", "content": text}],
    }).json()


def enable_desktop(client, enabled=True):
    assert client.put(AUTO, headers=DESKTOP, json={"enabled": enabled}).json() == {"enabled": enabled}


def discord(client, content, user="301", guild="100", source="discord_text"):
    return client.post("/internal/discord/message", headers=RELAY, json={
        "user_id": user, "server_id": guild, "channel_id": "200", "display_name": "Same nick",
        "source": source, "content": content, "model_id": "test-model",
    }).json()


def set_discord_consent(client, user, enabled=True):
    return client.post("/internal/discord/memory/consent", headers=RELAY, json={"user_id": user, "enabled": enabled})


def set_discord_automatic(client, user, enabled=True):
    return client.post(DISCORD_AUTO, headers=RELAY, json={"user_id": user, "enabled": enabled}).json()


@pytest.mark.parametrize("adapter", ["starimg", "ollama"])
def test_one_generation_and_no_technical_output_for_both_providers(adapter, monkeypatch, db_path):
    text = "Меня зовут Ирина. Я увлекаюсь фотографией. Мой проект называется Aurora."
    generated = envelope(candidate("Меня зовут Ирина"), candidate("Я увлекаюсь фотографией", "preference"),
                         candidate("Мой проект называется Aurora", "context"))
    original = httpx.Client
    requests = []

    def handler(request):
        requests.append(request.url.path)
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "test-model", "details": {"format": "gguf"}}]})
        if request.url.path == "/api/show":
            return httpx.Response(200, json={"details": {"format": "gguf"}})
        messages = json.loads(request.content)["messages"]
        assert messages[-1]["content"] == text
        assert "NERO_MEMORY_V1" in messages[0]["content"]
        reply = {"message": {"content": generated}}
        return httpx.Response(200, json=reply if adapter == "ollama" else {"choices": [reply]})

    monkeypatch.setattr(provider, "read_key", lambda: "test-key-only")
    monkeypatch.setattr(provider.httpx, "Client", lambda **kwargs: original(**kwargs, transport=httpx.MockTransport(handler)))
    instance = app(db_path)
    with TestClient(instance) as client:
        enable_desktop(client)
        assert desktop(client, text, model=adapter) == {"status": "ok", "text": "Обычный ответ."}
        records = client.get("/internal/memory", headers=DESKTOP).json()
        assert {row["value"] for row in records} == {"Ирина", "фотографией", "Aurora"}
        assert {(row["capture_method"], row["origin"], row["confidence"]) for row in records} == {("automatic", "desktop", 0.96)}
        assert instance.state.store.recent() == []
    assert requests == (["/api/tags", "/api/show", "/api/chat"] if adapter == "ollama" else ["/v1/chat/completions"])


def test_disabled_and_revoke_while_generation_in_progress(monkeypatch, db_path):
    text = "Меня зовут Ирина"
    calls = []
    instance = app(db_path)

    def upstream(payload):
        prepared = "NERO_MEMORY_V1" in payload.messages[0].content
        calls.append(prepared)
        if prepared:
            instance.state.store.set_automatic_memory("local-user", False)
            instance.state.store.set_automatic_memory("local-user", True)
        return {"status": "ok", "text": envelope(candidate(text))}

    monkeypatch.setattr(provider, "chat", upstream)
    with TestClient(instance) as client:
        assert client.get(AUTO, headers=DESKTOP).json() == {"enabled": False}
        assert client.put(AUTO, headers=RELAY, json={"enabled": True}).status_code == 403
        assert desktop(client, text)["text"] == "Обычный ответ."
        enable_desktop(client)
        assert desktop(client, text)["text"] == "Обычный ответ."
        assert instance.state.store.memories() == []
    assert calls == [False, True]


@pytest.mark.parametrize("text", [
    "Я люблю чай. Шучу, это сарказм.",
    "Конечно же, я люблю вставать в четыре утра /s.",
    "Я люблю шахматы?",
    "Возможно, я люблю шахматы.",
    "Сегодня я люблю всё, у меня прекрасное настроение.",
    "Маша сказала: я увлекаюсь рисованием.",
    "Чужая цитата:\nМеня зовут Маша.",
    "Я люблю кофе 🙃",
    "Я увлекаюсь политикой.",
    "Я увлекаюсь лечением депрессии.",
    "Мой проект называется закрытый проект под NDA.",
    "Мой ник api_key secret",
])
def test_ambiguous_sensitive_or_third_party_turn_never_requests_extraction(monkeypatch, db_path, text):
    instance = app(db_path)
    calls = []
    monkeypatch.setattr(provider, "chat", lambda payload: calls.append(payload) or {"status": "ok", "text": "Продолжаем."})
    with TestClient(instance) as client:
        enable_desktop(client)
        assert desktop(client, text)["text"] == "Продолжаем."
        assert instance.state.store.memories() == []
    assert len(calls) == 1 and not any("NERO_MEMORY_V1" in msg.content for msg in calls[0].messages)


@pytest.mark.parametrize("invalid", [
    candidate("Меня зовут Мария"),
    candidate("Меня зовут Ирина", "preference"),
    candidate("Меня зовут Ирина", confidence=0.65),
    candidate("Меня зовут Ирина", confidence="0.99"),
    candidate("Меня зовут Ирина", source="assistant"),
    candidate("Меня зовут Ирина", user_id="123"),
])
def test_untrusted_candidates_cannot_invent_history_or_attribution(monkeypatch, db_path, invalid):
    instance = app(db_path)
    monkeypatch.setattr(provider, "chat", lambda _: {"status": "ok", "text": envelope(invalid)})
    with TestClient(instance) as client:
        enable_desktop(client)
        assert desktop(client, "Меня зовут Ирина", history=[{"role": "user", "content": "Меня зовут Мария"}])["text"] == "Обычный ответ."
        assert instance.state.store.memories() == []


def test_duplicates_conflicts_corrections_and_deletion_persist(monkeypatch, db_path):
    selected = [candidate("Меня зовут Ирина")]
    monkeypatch.setattr(provider, "chat", lambda _: {"status": "ok", "text": envelope(*selected)})
    instance = app(db_path)
    with TestClient(instance) as client:
        enable_desktop(client)
        desktop(client, "Меня зовут Ирина")
        desktop(client, "Меня зовут Ирина")
        row, = instance.state.store.memories()
        selected[:] = [candidate("Меня зовут Ольга")]
        desktop(client, "Меня зовут Ольга")
        assert instance.state.store.memories() == [row]
        edit = {"category": "identity", "fact_key": "nickname", "value": "Ира"}
        corrected = client.patch(f"/internal/memory/{row['id']}", headers=DESKTOP, json=edit).json()
        assert corrected["id"] == row["id"] and corrected["capture_method"] == "manual" and corrected["confidence"] is None
        desktop(client, "Меня зовут Ольга")  # The old field was renamed and must not reappear.
        assert len(instance.state.store.memories()) == 1
        assert client.delete(f"/internal/memory/{row['id']}", headers=DESKTOP).json() == {"deleted": True}

    instance = app(db_path)
    with TestClient(instance) as client:
        assert client.get(AUTO, headers=DESKTOP).json() == {"enabled": True}
        selected[:] = [candidate("Мой ник Ира")]
        desktop(client, "Мой ник Ира")
        assert not instance.state.store.memories()
        selected[:] = [candidate("Меня зовут Ольга")]
        desktop(client, "Меня зовут Ольга")
        assert not instance.state.store.memories()
        assert client.post("/internal/memory/command", headers=DESKTOP, json={"content": "Запомни, что мой ник Ира"}).json() == {"text": "Факт сохранён в вашей памяти."}


def test_conflicting_statements_in_one_turn_cannot_seed_a_slot(monkeypatch, db_path):
    instance = app(db_path)
    monkeypatch.setattr(provider, "chat", lambda _: {"status": "ok", "text": envelope(candidate("Меня зовут Ирина"))})
    with TestClient(instance) as client:
        enable_desktop(client)
        desktop(client, "Меня зовут Ирина. Меня зовут Ольга.")
        assert not instance.state.store.memories()


def test_forgotten_preference_is_not_recreated_using_another_slot(monkeypatch, db_path):
    instance = app(db_path)
    monkeypatch.setattr(provider, "chat", lambda _: {"status": "ok", "text": envelope(candidate("Я люблю кофе", "preference"))})
    with TestClient(instance) as client:
        enable_desktop(client)
        instance.state.store.write_memory(("local", "local-user"), "preference", "favorite_drink", "кофе", "desktop_manual")
        desktop(client, "Я люблю кофе")
        row, = instance.state.store.memories()
        assert row["fact_key"] == "favorite_drink"
        assert client.delete(f"/internal/memory/{row['id']}", headers=DESKTOP).json() == {"deleted": True}
        assert desktop(client, "Я люблю кофе")["text"] == "Обычный ответ."
        assert instance.state.store.memories() == []


def test_opted_in_incompatible_model_can_return_plain_text(monkeypatch, db_path):
    instance = app(db_path)
    calls = []
    monkeypatch.setattr(provider, "chat", lambda payload: calls.append(payload) or {"status": "ok", "text": "Обычный ответ без кандидатов."})
    with TestClient(instance) as client:
        enable_desktop(client)
        assert desktop(client, "Я предпочитаю короткие ответы")["text"] == "Обычный ответ без кандидатов."
        assert not instance.state.store.memories()
    assert len(calls) == 1 and "NERO_MEMORY_V1" in calls[0].messages[0].content


def test_discord_automatic_consent_same_nick_guild_and_voice_isolation(monkeypatch, db_path):
    selected = [candidate("Меня зовут Ирина")]
    monkeypatch.setattr(provider, "chat", lambda _: {"status": "ok", "text": envelope(*selected)})
    instance = app(db_path)
    with TestClient(instance) as client:
        assert set_discord_automatic(client, "301") == {"enabled": False, "consent_required": True}
        assert client.post(DISCORD_AUTO, headers=DESKTOP, json={"user_id": "301", "enabled": True}).status_code == 403
        assert set_discord_consent(client, "301").status_code == 200
        assert set_discord_consent(client, "302").status_code == 200
        assert set_discord_automatic(client, "301") == {"enabled": True, "consent_required": False}
        spoken = discord(client, "Меня зовут Ирина", source="discord_voice")
        assert spoken["text"] == "Обычный ответ." and "private_text" not in spoken
        discord(client, "Меня зовут Ирина", user="302")
        selected[:] = [candidate("Меня зовут Ольга")]
        discord(client, "Меня зовут Ольга", guild="101")
        assert instance.state.store.memories("discord", "discord:100:301")[0]["origin"] == "discord_voice"
        assert instance.state.store.memories("discord", "discord:101:301")[0]["value"] == "Ольга"
        assert not instance.state.store.memories("discord", "discord:100:302")
        assert not instance.state.store.memories()
        assert set_discord_consent(client, "301", enabled=False).status_code == 200
        assert set_discord_consent(client, "301").status_code == 200
        discord(client, "Меня зовут Ольга", guild="102")
        assert not instance.state.store.memories("discord", "discord:102:301")


@pytest.mark.parametrize("raw,expected", [
    ("Обычный текст", "Обычный текст"),
    ('Ответ\n<<<NERO_MEMORY_V1>>>\n{"candidates": [', "Ответ"),
    ('Ответ\n```json\n<<<NERO_MEMORY_V1>>>\nnot-json\n<<<END_NERO_MEMORY>>>\n```', "Ответ"),
    ('Ответ\n<<<NERO_MEM', "Ответ"),
    ('Ответ\n<NERO_MEMORY_V1>\n{"candidates": []}', "Ответ"),
    ('{"answer":"Ответ","memory_candidates":[', "Ответ"),
    ('Ответ {"candidates": [', "Ответ"),
])
def test_reply_fallback_never_exposes_technical_block(raw, expected):
    assert split_reply(raw) == (expected, [])

"""Synthetic entry-point checks; no credentials or real network."""
import json

import pytest
from fastapi.testclient import TestClient
from nero_backend import provider
from nero_backend.app import create_app
from nero_backend.config import Settings
from nero_backend.personality import NERO_SYSTEM_PROMPT, STYLE_PROMPTS
from nero_backend.recent_context import RecentContext, POLICY
from nero_backend.voice_dialogue import DialogueSettings
from test_ai_registry import harness, create, assign, action, result, adapter

HEADERS = {"Authorization": "Bearer " + "b" * 64}
BODY = dict(server_id="100", channel_id="200", user_id="300", display_name="Synthetic",
            source="discord_voice", model_id="test", content="первый выбор: маяк")


@pytest.mark.parametrize("source", ["discord_text", "discord_voice"])
def test_accepted_turns_survive_activation_window_and_isolate_audience(monkeypatch, db_path, source):
    calls = []
    monkeypatch.setattr(provider, "chat", lambda p: calls.append(p) or {"status": "ok", "text": "Я поняла: " + p.messages[-1].content})
    app = create_app(Settings(), session_token="a" * 64, relay_token="b" * 64, database_path=db_path)
    body = {**BODY, "source": source}
    with TestClient(app) as client:
        def send(**changes):
            assert client.post("/internal/discord/message", headers=HEADERS, json={**body, **changes}).json()["status"] == "ok"
            return [m.content for m in calls[-1].messages]
        send()
        send(content="промежуточный вопрос о погоде")
        assert body["content"] in send(content="вернёмся к маяку")
        # No clock/window is consulted by the gateway; another participant cannot evict this scope.
        for changes in ({"user_id": "301"}, {"channel_id": "201"}, {"server_id": "101"},
                        {"source": "discord_text" if source == "discord_voice" else "discord_voice"}):
            assert body["content"] not in send(content="чужой запрос", **changes)
        assert body["content"] in send(content="снова маяк")
        # Legacy caller-supplied context cannot import someone else's private episode.
        if source == "discord_voice":
            assert "PRIVATE_FAKE" not in " ".join(send(content="дальше", voice_previous={"user": "PRIVATE_FAKE", "assistant": "PRIVATE_FAKE"}))
        send(content="Запомни, что мой любимый цвет — бирюзовый")
        assert "бирюзовый" not in " ".join(send(content="обычный вопрос"))


def test_budget_eviction_and_clean_activation_default():
    cache = RecentContext()
    for scope in range(100):
        for n in range(30):
            cache.accept(scope, f"{n} маяк" + "x" * 1000, "ответ" * 250)
    assert len(cache.scopes) == POLICY["scopes"]
    assert not cache.select(0, "маяк")
    pairs = cache.select(99, "маяк", 3000)
    assert sum(len(u) + len(a) for u, a in pairs) <= 3000
    assert not cache.select(99, "маяк", -1)
    cache.accept("oversized", "вопрос", "x" * 8001)
    assert not cache.select("oversized", "вопрос")
    assert not DialogueSettings().enabled
    assert DialogueSettings.parse("1,15,1,0").enabled


def test_failed_requests_and_private_commands_do_not_seed_recent_history(monkeypatch, db_path):
    calls = []
    def upstream(payload):
        calls.append(payload)
        if payload.messages[-1].content == "FAILED_FAKE":
            return {"status": "provider_error"}
        return {"status": "ok", "text": "Я поняла."}
    monkeypatch.setattr(provider, "chat", upstream)
    app = create_app(Settings(), session_token="a" * 64, relay_token="b" * 64, database_path=db_path)
    with TestClient(app) as client:
        app.state.store.set_discord_memory_consent("300", True)
        def send(text):
            return client.post("/internal/discord/message", headers=HEADERS, json={**BODY, "content": text}).json()
        assert send("FAILED_FAKE")["status"] == "provider_error"
        assert send("Запомни, что мой любимый цвет — бирюзовый").get("private_text")
        send("обычный вопрос")
        wire = " ".join(m.content for m in calls[-1].messages)
        assert "FAILED_FAKE" not in wire and "бирюзовый" not in wire
        assert not app.state.store.recent()  # No Discord transcript is persisted.


@pytest.mark.parametrize("protocol", ["chat_completions", "responses", "anthropic"])
@pytest.mark.parametrize("source", ["desktop", "discord_text", "discord_voice"])
@pytest.mark.parametrize("style", list(STYLE_PROMPTS))
def test_identity_and_style_through_all_entry_points(harness, protocol, source, style):
    app, client, _ = harness
    captured = []
    def handler(request):
        captured.append(json.loads(request.content))
        import httpx
        return httpx.Response(200, json=result(protocol, "Я поняла."))
    app.state.ai_registry.adapter_factory = lambda p, base: adapter(p, handler)
    identifier = create(client, chat_protocol=protocol)
    app.state.ai_registry.bind_key(identifier, 1)
    assert assign(client, identifier)["status"] == "ok"
    if source == "desktop":
        response = client.post("/internal/provider/chat", headers={"Authorization": "Bearer " + "a" * 64}, json={
            "provider": "registered", "model_id": "configured-route", "messages": [
                {"role": "system", "content": NERO_SYSTEM_PROMPT + "\n" + STYLE_PROMPTS[style]},
                {"role": "user", "content": "Синтетический вопрос"}]})
    else:
        response = client.post("/internal/discord/message", headers=HEADERS,
                               json={**BODY, "source": source, "personality_style": style})
    assert response.json()["status"] == "ok", response.text
    wire = json.dumps(captured[0], ensure_ascii=False)
    assert NERO_SYSTEM_PROMPT.splitlines()[0] in wire
    assert "я поняла" in wire and "женском роде" in wire
    assert STYLE_PROMPTS[style].splitlines()[0] in wire

"""Synthetic SQLite + HTTP regressions; global fixture forbids network/DNS."""
import json

import pytest
from fastapi.testclient import TestClient

from nero_backend import provider
from nero_backend.context_engine import (
    RetrievalConsent, input_budget, lexical_pairs, retrieve, wire_size, WIRE_BYTES,
)
from nero_backend.identity import ConversationIdentity, DiscordActor
from nero_backend.storage import MessageStore
from test_context_stage_a import BODY, HEADERS
from test_social_memory import make_app, DESKTOP, RELAY, chat
from test_ai_registry import harness, create, assign, adapter, result


def desktop(client, **changes):
    body = {"model_id": "test", "messages": [{"role": "system", "content": "Я поняла."},
            {"role": "user", "content": "Вернёмся к маяку и любимому цвету"}]}
    return client.post("/internal/provider/chat", headers=DESKTOP, json={**body, **changes})


def test_restart_old_history_facts_delete_and_legacy_payload(monkeypatch, db_path):
    calls = []
    monkeypatch.setattr(provider, "chat", lambda p: calls.append(p) or {"status": "ok", "text": "Я поняла."})
    with TestClient(make_app(db_path)) as client:
        messages = [{"role": "user", "content": "Для маяка выбрали медный купол"},
                    {"role": "assistant", "content": "Я поняла выбор купола."}]
        for i in range(150):
            messages.extend([{"role": "user", "content": f"Погода {i}"},
                             {"role": "assistant", "content": f"Облачно {i}"}])
        assert client.post("/internal/history/append", headers=DESKTOP, json=messages).status_code == 200
        assert client.post("/internal/memory/command", headers=DESKTOP,
                           json={"content": "Запомни, что мой любимый цвет — бирюзовый"}).status_code == 200
    with TestClient(make_app(db_path)) as client:
        assert desktop(client).json()["status"] == "ok"
        payload = calls[-1]
        texts = [m.content for m in payload.messages]
        assert messages[0]["content"] in texts  # Older than UI's last 100 messages.
        assert "Погода 148" in texts and "Погода 149" in texts
        assert "бирюзовый" in str(payload.memories)
        assert len(texts) <= 20
        # An old client's explicit context is still accepted, without duplication.
        old = [{"role": "system", "content": "Я поняла."}, *messages[:2],
               {"role": "user", "content": "маяк"}]
        assert desktop(client, messages=old).json()["status"] == "ok"
        assert sum(m.content == messages[0]["content"] for m in calls[-1].messages) == 1
        assert client.delete("/internal/history", headers=DESKTOP).status_code == 200
        for row in client.get("/internal/memory", headers=DESKTOP).json():
            assert client.delete(f"/internal/memory/{row['id']}", headers=DESKTOP).status_code == 200
        desktop(client)
        assert messages[0]["content"] not in [m.content for m in calls[-1].messages]
        assert not calls[-1].memories


def test_contract_consent_and_no_desktop_leak_to_discord(db_path):
    store = MessageStore(db_path)
    store.initialize()
    store.append([{"role": "user", "content": "маяк медный"}, {"role": "assistant", "content": "поняла"}])
    store.upsert_memory("preference", "favorite_color", "бирюзовый")
    local = ConversationIdentity.desktop("")
    disabled = retrieve(store, local, "маяк цвет", consent=RetrievalConsent(False, False), budget=10000)
    assert not disabled.pairs and not disabled.facts and not disabled.guidance
    for source in ("discord_text", "discord_voice"):
        identity = ConversationIdentity.discord(DiscordActor(user_id="300", display_name="Synthetic"), source,
                                                None if source == "discord_text" else "100", "200", None)
        context = retrieve(store, identity, "маяк цвет", consent=RetrievalConsent(), budget=10000)
        assert not context.pairs and not context.facts


def test_discord_saved_fact_restart_revoke_delete_and_scope(monkeypatch, db_path):
    calls = []
    monkeypatch.setattr(provider, "chat", lambda p: calls.append(p) or {"status": "ok", "text": "Я поняла."})
    with TestClient(make_app(db_path)) as client:
        client.post("/internal/discord/memory/consent", headers=RELAY, json={"user_id": "300", "enabled": True})
        assert chat(client, "Запомни, что мой любимый цвет — бирюзовый", guild="dm").get("private_text")
    with TestClient(make_app(db_path)) as client:
        chat(client, "мой любимый цвет", guild="dm")
        assert "бирюзовый" in str(calls[-1].memories)
        for changes in ({"user": "301", "guild": "dm"}, {"guild": "100"}, {"guild": "100", "source": "discord_voice"}):
            chat(client, "мой любимый цвет", **changes)
            assert "бирюзовый" not in str(calls[-1].memories)
        client.post("/internal/discord/memory/consent", headers=RELAY, json={"user_id": "300", "enabled": False})
        chat(client, "мой любимый цвет", guild="dm")
        assert not calls[-1].memories
        assert chat(client, "Забудь, что мой любимый цвет — бирюзовый", guild="dm")["private_text"] == "Запись удалена."
        client.post("/internal/discord/memory/consent", headers=RELAY, json={"user_id": "300", "enabled": True})
        chat(client, "мой любимый цвет", guild="dm")
        assert not calls[-1].memories


@pytest.mark.parametrize("source", ["discord_text", "discord_voice"])
def test_fact_consent_never_enables_transcript_restart(monkeypatch, db_path, source):
    calls = []
    monkeypatch.setattr(provider, "chat", lambda p: calls.append(p) or {"status": "ok", "text": "поняла"})
    with TestClient(make_app(db_path)) as client:
        assert client.post("/internal/discord/memory/consent", headers=RELAY,
                           json={"user_id": "300", "enabled": True}).status_code == 200
        chat(client, "Выбрали медный купол маяка", source=source)
        chat(client, "маяк", source=source)
        assert "Выбрали медный купол маяка" in [m.content for m in calls[-1].messages]
    with TestClient(make_app(db_path)) as client:
        chat(client, "маяк", source=source)
        assert "Выбрали медный купол маяка" not in [m.content for m in calls[-1].messages]
        assert not client.app.state.store.recent()


@pytest.mark.parametrize("unsafe", ["Неро, пожалуйста, запомни, что мой цвет синий", "/nero episode", "пароль sk_abcdefghijk", "Это личный эпизод", "Мой диагноз секретен"])
def test_private_secret_commands_and_incomplete_pairs_excluded(monkeypatch, db_path, unsafe):
    calls = []
    monkeypatch.setattr(provider, "chat", lambda p: calls.append(p) or {"status": "ok", "text": "поняла"})
    with TestClient(make_app(db_path)) as client:
        rows = [{"role": "user", "content": unsafe}, {"role": "assistant", "content": "Ответ о маяке"},
                {"role": "user", "content": "Неудачный одиночный вопрос о маяке"}]
        client.post("/internal/history/append", headers=DESKTOP, json=rows)
        desktop(client, messages=[*rows, {"role": "user", "content": "маяк"}])
        wire = str(calls[-1].messages)
        assert unsafe not in wire and rows[-1]["content"] not in wire


def test_lexical_selection_verbatim_whole_pairs_recent_priority_and_budget():
    pairs = [("маяк медный купол", "Решение принято.")]
    pairs += [(f"погода {i}", f"облачно {i}") for i in range(200)]
    selected = lexical_pairs(pairs, "маяк", 12000)
    assert selected == [pairs[0], *pairs[-2:]]
    recent_cost = sum(wire_size([{"role": r, "content": t} for r, t in zip(("user", "assistant"), p)]) for p in pairs[-2:])
    assert lexical_pairs(pairs, "маяк", recent_cost) == pairs[-2:]
    assert not lexical_pairs(pairs, "маяк", 0)
    assert not lexical_pairs(pairs, "маяк", -100)
    assert input_budget(4096) == 3072 and input_budget(500) == 0


@pytest.mark.parametrize("protocol", ["chat_completions", "responses", "anthropic"])
@pytest.mark.parametrize("source", ["desktop", "discord_text", "discord_voice"])
def test_retrieval_actual_wire_through_protocols(harness, protocol, source):
    app, client, _ = harness
    captured = []
    def handler(request):
        import httpx
        captured.append(json.loads(request.content))
        return httpx.Response(200, json=result(protocol, "Я поняла."))
    app.state.ai_registry.adapter_factory = lambda p, base: adapter(p, handler)
    identifier = create(client, chat_protocol=protocol)
    app.state.ai_registry.bind_key(identifier, 1)
    assign(client, identifier)
    for i in range(30):
        pair = (f"маяк {i} " + "ю" * 1000, "Я поняла " + "я" * 1000)
        if source == "desktop":
            app.state.store.append([{"role": r, "content": t} for r, t in zip(("user", "assistant"), pair)])
        else:
            app.state.recent_context.accept((source, "100", "200", "300", False), *pair)
    if source == "desktop":
        reply = desktop(client, provider="registered")
    else:
        reply = client.post("/internal/discord/message", headers=HEADERS, json={**BODY, "source": source, "content": "маяк"})
    assert reply.json()["status"] == "ok", reply.text
    assert len(captured) == 1
    wire = json.dumps(captured[0], ensure_ascii=False).encode()
    assert len(wire) <= WIRE_BYTES
    assert "маяк 29" in wire.decode()
    print(f"wire {protocol}/{source}: {len(wire)} bytes")


def test_final_wire_guard_includes_unicode_and_memory_wrapping(monkeypatch):
    monkeypatch.setattr(provider, "read_key", lambda: pytest.fail("must reject before credentials/network"))
    payload = provider.ChatRequest(model_id="synthetic", messages=[
        {"role": "system", "content": "ю" * 8000}, {"role": "user", "content": "я" * 8000}],
        memories=["я" * 3000])
    assert provider.chat(payload) == {"status": "message_too_large"}


def test_streamed_sqlite_baseline_measurement(db_path):
    import time
    import tracemalloc
    store = MessageStore(db_path)
    store.initialize()
    rows = [{"role": "user", "content": "Для маяка выбрали медный купол"},
            {"role": "assistant", "content": "Я поняла выбор."}]
    for i in range(2000):
        rows.extend([{"role": "user", "content": f"Погода {i} " + "облачно " * 20},
                     {"role": "assistant", "content": f"Прогноз {i} " + "ясно " * 20}])
    store.append(rows)
    started = time.perf_counter()
    context = retrieve(store, ConversationIdentity.desktop(""), "маяк", consent=RetrievalConsent(), budget=12000)
    elapsed = time.perf_counter() - started
    tracemalloc.start()
    retrieve(store, ConversationIdentity.desktop(""), "маяк", consent=RetrievalConsent(), budget=12000)
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    assert context.pairs[0] == (rows[0]["content"], rows[1]["content"])
    assert context.pairs[-1][0] == rows[-2]["content"]
    print(f"SQLite 2001 pairs: {elapsed * 1000:.1f} ms untraced; separate traced Python peak {peak} bytes; selected {len(context.pairs)} pairs")

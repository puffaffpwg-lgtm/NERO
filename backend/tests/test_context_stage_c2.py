"""Synthetic context-window tests. No external API or credentials."""
import json
import sqlite3
import pytest
import httpx
from pydantic import ValidationError
from nero_backend.ai_registry import Registry, ManageAction
from nero_backend import provider
from nero_backend.context_engine import input_budget, wire_size
from nero_backend.ai_adapters import AdapterError
from test_ai_registry import harness, create, assign, adapter, result, OWNER, action
from test_context_stage_b import desktop
from test_context_stage_a import BODY, HEADERS


@pytest.mark.parametrize("value", [0, -1, 1024, 10000001, True, 4000.5, "4000"])
def test_invalid_window(value):
    with pytest.raises(ValidationError):
        ManageAction(op="assign", task="dialogue", context_tokens=value)


def test_old_database_migration_and_unset(db_path):
    registry = Registry(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(db_path) as db:
        db.execute("CREATE TABLE ai_task_routes(task TEXT PRIMARY KEY,provider_id TEXT,model_id TEXT,voice_id TEXT,consent_revision INTEGER,enabled INTEGER)")
        db.execute("INSERT INTO ai_task_routes VALUES('dialogue',NULL,'old-model','',NULL,0)")
    registry.initialize()
    registry.initialize()
    route = registry.snapshot()["routes"][0]
    assert route["context_tokens"] is None and route["model_id"] == "old-model"
    assert input_budget(None) == 36000
    assert input_budget(10000000) == 36000


@pytest.mark.parametrize("protocol", ["chat_completions", "responses", "anthropic"])
@pytest.mark.parametrize("source", ["desktop", "discord_text", "discord_voice"])
def test_selected_route_actual_wire(harness, protocol, source):
    app, client, _ = harness
    captured = []
    def handler(request):
        captured.append(request.content)
        return httpx.Response(200, json=result(protocol, "Я поняла."))
    app.state.ai_registry.adapter_factory = lambda p, base: adapter(p, handler)
    identifier = create(client, chat_protocol=protocol)
    app.state.ai_registry.bind_key(identifier, 1)
    assert assign(client, identifier, context_tokens=12000)["status"] == "ok"
    for i in range(25):
        pair = (f"маяк {i} " + "ю" * 400, "Я поняла " + "я" * 400)
        if source == "desktop":
            app.state.store.append([{"role": r, "content": t} for r, t in zip(("user", "assistant"), pair)])
        else:
            app.state.recent_context.accept((source, "100", "200", "300", False), *pair)
    if source == "desktop":
        response = desktop(client, provider="registered")
    else:
        response = client.post("/internal/discord/message", headers=HEADERS, json={**BODY, "source": source, "content": "маяк"})
    assert response.json()["status"] == "ok", response.text
    assert len(captured) == 1
    assert len(captured[0]) <= 12000 - 1024
    body = json.loads(captured[0])
    assert body["model"] == "manual-model"
    assert "маяк 24" in captured[0].decode()
    assert body.get("max_tokens", body.get("max_output_tokens")) == 1024
    # Mandatory input failure must not call any adapter or change destination.
    assign(client, identifier, context_tokens=1025)
    before = len(captured)
    response = desktop(client, provider="registered")
    assert response.json()["status"] == "model_context_too_small"
    assert len(captured) == before


def test_task_independence_reset_and_max(harness):
    app, client, _ = harness
    identifier = create(client)
    assign(client, identifier, context_tokens=12000)
    assign(client, identifier, task="memory", context_tokens=1025)
    assert app.state.ai_registry.context_window() == 12000
    assert app.state.ai_registry.context_window("memory") == 1025
    assign(client, identifier)
    assert app.state.ai_registry.context_window() is None
    assign(client, identifier, context_tokens=10000000)
    assert app.state.ai_registry.context_window() == 10000000
    assert assign(client, identifier, task="speech", context_tokens=12000)["status"] != "ok"


def test_fitting_keeps_identity_question_pairs_and_estimate():
    payload = provider.ChatRequest(model_id="unknown-model", messages=[
        {"role": "system", "content": "identity"},
        *[{"role": r, "content": f"маяк {i} {r}"} for i in range(8) for r in ("user", "assistant")],
        {"role": "user", "content": "маяк"}], memories=["safe fact " * 1000])
    assert provider.fit_model_budget(payload, None) is payload
    fitted = provider.fit_model_budget(payload, 5000)
    assert fitted.messages[0].content == "identity" and fitted.messages[-1].content == "маяк"
    assert "маяк 7 user" in [m.content for m in fitted.messages]
    assert len([m for m in fitted.messages if m.role != "system"]) % 2 == 1
    assert wire_size(provider.prepared_messages(fitted)) <= 5000 - 1024
    with pytest.raises(AdapterError, match="model_context_too_small"):
        provider.fit_model_budget(payload, 1025)


@pytest.mark.parametrize("tokens", [None, 10000000])
def test_max_and_unset_bound_large_optional_input(tokens):
    from nero_backend.ai_adapters import build_payload
    payload = provider.ChatRequest(model_id="\U0001f600" * 200, messages=[
        {"role": "system", "content": "identity"},
        {"role": "user", "content": "current question"}], memories=[])
    if tokens is not None:
        payload = payload.model_copy(update={"memories": ["fact " * 10000]})
    fitted = provider.fit_model_budget(payload, tokens)
    messages = provider.prepared_messages(fitted)
    for protocol in ("chat_completions", "responses", "anthropic"):
        body = build_payload(protocol, payload.model_id, messages)
        assert len(json.dumps(body, ensure_ascii=False).encode()) <= 36000
    oversized = payload.model_copy(update={"messages": [provider.ChatMessage(role="system", content="я" * 8000),
        provider.ChatMessage(role="system", content="ю" * 8000), provider.ChatMessage(role="user", content="я" * 8000)]})
    with pytest.raises(AdapterError):
        provider.prepared_messages(provider.fit_model_budget(oversized, tokens))


def test_memory_route_enforces_own_window_before_api(harness):
    app, client, calls = harness
    identifier = create(client)
    app.state.ai_registry.bind_key(identifier, 1)
    assign(client, identifier, context_tokens=12000)
    assign(client, identifier, task="memory", context_tokens=1025)
    payload = provider.ChatRequest(model_id="ignored", messages=[{"role": "system", "content": "identity"},
        {"role": "user", "content": "question"}])
    with pytest.raises(AdapterError, match="model_context_too_small"):
        app.state.ai_registry.chat(payload, "memory")
    assert calls == []
    assert app.state.ai_registry.chat(payload)["status"] == "ok"
    assert json.loads(calls[-1].content)["model"] == "manual-model"


def test_small_discord_budget_has_private_error_no_accept(harness):
    app, client, calls = harness
    identifier = create(client)
    assign(client, identifier, context_tokens=1025)
    before = dict(app.state.recent_context.scopes)
    response = client.post("/internal/discord/message", headers=HEADERS, json=BODY).json()
    assert response["status"] == "ok" and response["private_text"] and not response.get("text")
    assert app.state.recent_context.scopes == before
    assert calls == []

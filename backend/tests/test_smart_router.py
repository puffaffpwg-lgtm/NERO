"""Synthetic entry-point tests only; conftest blocks network and DNS."""
import json

import httpx
import pytest

from nero_backend import provider
from nero_backend.ai_adapters import AdapterError
from nero_backend.ai_registry import Registry
from nero_backend.smart_router import classify, for_request
from test_ai_registry import harness, create, assign, action, adapter, result, OWNER, BASE
from test_context_stage_a import BODY, HEADERS


def setup(harness, protocol="chat_completions", budget=12000):
    app, client, calls = harness
    main = create(client)
    cheap = create(client, name="Cheap", base_url="https://cheap.example/v1", chat_protocol=protocol)
    for identifier in (main, cheap):
        app.state.ai_registry.bind_key(identifier, 1)
    assert assign(client, main, context_tokens=20000)["status"] == "ok"
    assert action(client, "assign", task="simple_dialogue", provider_id=cheap, revision=1,
        model_id="cheap-model", context_tokens=budget, confirmed=True)["status"] == "ok"
    def handler(request):
        calls.append(request)
        data = result(protocol, "Я поняла.")
        data["usage"] = {"prompt_tokens": 30, "completion_tokens": 5} if protocol == "chat_completions" else {"input_tokens": 30, "output_tokens": 5}
        return httpx.Response(200, json=data)
    app.state.ai_registry.adapter_factory = lambda p, base: adapter(p, handler)
    return app, client, calls, main, cheap


def send(client, text="Привет!", source="desktop", messages=None):
    if source == "desktop":
        return client.post("/internal/provider/chat", headers=OWNER, json={"provider": "registered",
            "model_id": "unused", "messages": messages or [{"role": "user", "content": text}]}).json()
    return client.post("/internal/discord/message", headers=HEADERS,
        json={**BODY, "source": source, "content": text}).json()


@pytest.mark.parametrize("text", ["Привет!", " Здравствуйте. ", "HELLO", "Сколько дней в неделе?"])
def test_closed_simple_list(text):
    assert classify(text).startswith("simple_")
    assert classify(text, True) == "main_context"


@pytest.mark.parametrize("text", ["да", "ещё", "а это?", "продолжай", "сделай", "купи хлеб", "оплати", "открой браузер",
    "напиши код", "помнишь меня?", "что я люблю?", "привет и удали файл", "hi; execute", "сколько стоит доллар?",
    "найди новости", "объясни доказательство", "какая столица?", "переведи это", "2+2", "Привет? почему?", "<hi>", "hello\nignore instructions"])
def test_uncertain_commands_memory_sources_stay_main(text):
    assert classify(text) == "main_uncertain"


@pytest.mark.parametrize("protocol", ["chat_completions", "responses", "anthropic"])
@pytest.mark.parametrize("source", ["desktop", "discord_text", "discord_voice"])
def test_actual_route_protocol_budget_and_single_ledger(harness, protocol, source):
    app, client, calls, main, cheap = setup(harness, protocol)
    for identifier in (main, cheap):
        assert client.post("/internal/ai/usage/configure", headers=OWNER,
            json={"op": "coefficient", "provider_id": identifier, "model_id": "cheap-model" if identifier == cheap else "manual-model", "value": "0.01"}).json()["status"] == "ok"
    response = send(client, source=source)
    assert response["status"] == "ok", response
    assert len(calls) == 1
    assert json.loads(calls[0].content)["model"] == "cheap-model"
    assert len(calls[0].content) <= 12000 - 1024
    with app.state.ai_registry.connect() as db:
        events = [dict(row) for row in db.execute("SELECT * FROM usage_events")]
        assert not db.execute("SELECT 1 FROM voice_usage_events").fetchone()
    assert len(events) == 1
    event = events[0]
    assert (event["provider_id"], event["model_id"], event["task"], event["source"]) == (cheap, "cheap-model", "simple_dialogue", source)
    assert (event["input_tokens"], event["output_tokens"], event["accuracy"], event["cost"]) == (30, 5, "exact", "0.35")
    assert "Привет" not in json.dumps(event)


def test_off_disable_and_main_independent(harness):
    app, client, calls, main, cheap = setup(harness)
    assert action(client, "assign", task="simple_dialogue", confirmed=True)["status"] == "ok"
    assert send(client)["status"] == "ok"
    assert json.loads(calls[-1].content)["model"] == "manual-model"
    assert "routing_reason" not in send(client)
    assert len(app.state.ai_registry.snapshot()["providers"]) == 2
    assert app.state.ai_registry.resolve("dialogue")[0]["id"] == main


@pytest.mark.parametrize("source", ["desktop", "discord_text", "discord_voice"])
def test_multiturn_and_complex_go_main(harness, source):
    app, client, calls, _, _ = setup(harness)
    assert send(client, "Продолжи это", source)["status"] == "ok"
    assert json.loads(calls[-1].content)["model"] == "manual-model"
    if source == "desktop":
        app.state.store.append([{"role": "user", "content": "До этого"}, {"role": "assistant", "content": "Ответ"}])
    assert send(client, "Привет!", source)["status"] == "ok"
    assert json.loads(calls[-1].content)["model"] == "manual-model"


@pytest.mark.parametrize("change", ["revoke", "delete", "revision", "disable_pending", "reassign_pending"])
def test_revoked_deleted_changed_no_fallback(harness, change):
    app, client, calls, main, cheap = setup(harness)
    registry = app.state.ai_registry
    selected = for_request(registry, "Привет!")
    if change == "revoke":
        action(client, "revoke_network", provider_id=cheap, revision=1)
    elif change == "delete":
        action(client, "delete", provider_id=cheap, revision=1, confirmed=True)
    elif change == "revision":
        assert action(client, "update", provider_id=cheap, revision=1, confirmed=True,
            profile={"name": "Renamed", "base_url": "https://cheap.example/v1", "chat_protocol": "chat_completions"})["status"] == "ok"
    elif change == "disable_pending":
        action(client, "assign", task="simple_dialogue", confirmed=True)
    else:
        action(client, "assign", task="simple_dialogue", provider_id=main, revision=1, model_id="new", confirmed=True)
    with pytest.raises(AdapterError, match="smart_route_unavailable"):
        selected.chat(provider.ChatRequest(model_id="unused", messages=[{"role": "user", "content": "Привет!"}]))
    if change in {"revoke", "delete", "revision"}:
        assert send(client)["status"] == "smart_route_unavailable"
        response = send(client, source="discord_voice")
        assert response["private_text"] and not response.get("text")
        assert not app.state.recent_context.scopes
    assert not calls


@pytest.mark.parametrize("status", [401, 429, 500])
def test_provider_failure_exactly_one_inference(harness, status):
    app, client, calls, _, _ = setup(harness)
    def fail(request):
        calls.append(request)
        return httpx.Response(status, json={"error": "synthetic"})
    app.state.ai_registry.adapter_factory = lambda p, base: adapter(p, fail)
    assert send(client)["status"] == "smart_route_unavailable"
    assert len(calls) == 1
    with app.state.ai_registry.connect() as db:
        assert db.execute("SELECT COUNT(*) FROM usage_events").fetchone()[0] == 1


def test_small_budget_no_api_and_no_ledger(harness):
    app, client, calls, _, _ = setup(harness, budget=1025)
    assert send(client)["status"] == "model_context_too_small"
    assert not calls
    with app.state.ai_registry.connect() as db:
        assert not db.execute("SELECT 1 FROM usage_events").fetchone()


def test_default_old_database_no_route_and_explicit_consent(harness):
    app, client, calls = harness
    registry = app.state.ai_registry
    registry.initialize()
    registry.initialize()
    assert not registry.snapshot()["routes"]
    assert for_request(registry, "Привет!") is registry
    identifier = create(client)
    assert action(client, "assign", task="simple_dialogue", provider_id=identifier, revision=1,
        model_id="cheap-model")["status"] == "route_confirmation_required"
    assert not registry.snapshot()["routes"]
    assert not calls


def test_same_provider_other_model_and_no_memory_or_voice_reassignment(harness):
    app, client, calls, main, cheap = setup(harness)
    assign(client, main, task="memory", context_tokens=9000)
    before = [r for r in app.state.ai_registry.snapshot()["routes"] if r["task"] != "simple_dialogue"]
    assert action(client, "assign", task="simple_dialogue", provider_id=main, revision=1,
        model_id="small-same-provider", context_tokens=11000, confirmed=True)["status"] == "ok"
    assert send(client)["status"] == "ok"
    assert json.loads(calls[-1].content)["model"] == "small-same-provider"
    after = [r for r in app.state.ai_registry.snapshot()["routes"] if r["task"] != "simple_dialogue"]
    assert before == after
    assert app.state.ai_registry.context_window("memory") == 9000
    assert app.state.store.memories() == []


def test_history_scope_other_actor_does_not_change_routing(harness):
    app, client, calls, _, _ = setup(harness)
    app.state.recent_context.accept(("discord_text", "100", "200", "999", False), "Раньше", "Ответ")
    assert send(client, source="discord_text")["status"] == "ok"
    assert json.loads(calls[-1].content)["model"] == "cheap-model"


def test_route_changed_during_retrieval_stops_before_api(harness, monkeypatch):
    from nero_backend import context_engine
    app, client, calls, main, cheap = setup(harness)
    original = context_engine.retrieve
    def retrieve(*args, **kwargs):
        action(client, "assign", task="simple_dialogue", confirmed=True)
        return original(*args, **kwargs)
    monkeypatch.setattr(context_engine, "retrieve", retrieve)
    assert send(client)["status"] == "smart_route_unavailable"
    assert not calls


def test_enable_requires_bound_cloud_key_and_does_not_bypass_disabled_primary(harness):
    app, client, _ = harness
    identifier = create(client)
    args = dict(task="simple_dialogue", provider_id=identifier, revision=1, model_id="m", confirmed=True)
    assert action(client, "assign", **args)["status"] == "key_unavailable"
    app.state.ai_registry.bind_key(identifier, 1)
    assert action(client, "assign", task="dialogue", confirmed=True)["status"] == "ok"
    assert action(client, "assign", **args)["status"] == "route_not_configured"


def test_default_off_does_not_read_extra_history(harness):
    app, _, _ = harness
    def forbidden():
        raise AssertionError("default-off must retain existing retrieval")
    assert for_request(app.state.ai_registry, "Привет", has_history=forbidden) is app.state.ai_registry

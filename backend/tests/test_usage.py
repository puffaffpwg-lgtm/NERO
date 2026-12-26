"""D1 synthetic HTTP contracts; global fixture prohibits real network/DNS."""
import json
import sqlite3
from decimal import Decimal

import httpx
import pytest
from fastapi.testclient import TestClient

from nero_backend import provider
from nero_backend.ai_registry import Registry
from nero_backend.app import create_app
from nero_backend.config import Settings
from nero_backend.usage import observe
from test_ai_registry import harness, create, assign, adapter, action, result, OWNER, RELAY, SECRET
from test_context_stage_a import BODY, HEADERS

ROOT = "/internal/ai/usage"


def stats(client, **params):
    response = client.get(ROOT, headers=OWNER, params=params)
    assert response.status_code == 200, response.text
    return response.json()


def configure(client, identifier, op, value, model=""):
    response = client.post(ROOT + "/configure", headers=OWNER,
                          json={"provider_id": identifier, "op": op, "value": value, "model_id": model})
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "ok", response.text


def chat(client, text="Вопрос", **extra):
    return client.post("/internal/provider/chat", headers=OWNER, json={"provider": "registered", "model_id": "unused",
                       "messages": [{"role": "user", "content": text}], **extra}).json()


def setup(harness, protocol="chat_completions", **draft):
    app, client, calls = harness
    identifier = create(client, chat_protocol=protocol, **draft)
    app.state.ai_registry.bind_key(identifier, 1)
    assign(client, identifier)
    return app, client, identifier


def install(app, data, status=200):
    calls = []
    def handler(request):
        calls.append(request)
        return httpx.Response(status, json=data)
    app.state.ai_registry.adapter_factory = lambda p, base: adapter(p, handler)
    return calls


def payload(protocol, incoming=11, outgoing=7):
    data = result(protocol, "Синтетический ответ")
    data["usage"] = ({"prompt_tokens": incoming, "completion_tokens": outgoing, "total_tokens": 999999,
                      "prompt_tokens_details": {"cached_tokens": min(3, incoming) if type(incoming) is int and incoming >= 0 else 0}} if protocol == "chat_completions" else
                     {"input_tokens": incoming, "output_tokens": outgoing, "total_tokens": 999999,
                      "input_tokens_details": {"cached_tokens": min(3, incoming) if type(incoming) is int and incoming >= 0 else 0}})
    if protocol == "anthropic":
        data["usage"].update(cache_read_input_tokens=3, cache_creation_input_tokens=5,
                             cache_creation={"ephemeral_5m_input_tokens": 5})
    return data


@pytest.mark.parametrize("protocol", ["chat_completions", "responses", "anthropic"])
@pytest.mark.parametrize("source", ["desktop", "discord_text", "discord_voice"])
def test_actual_usage_all_protocols_sources_and_privacy(harness, protocol, source):
    app, client, identifier = setup(harness, protocol)
    configure(client, identifier, "balance", "100")
    configure(client, identifier, "coefficient", "0.000000000001", "manual-model")
    calls = install(app, payload(protocol))
    if source == "desktop":
        response = chat(client, "Уникальный текст запроса D1")
    else:
        response = client.post("/internal/discord/message", headers=HEADERS,
                               json={**BODY, "source": source, "content": "Уникальный текст запроса D1"}).json()
    assert response["status"] == "ok"
    state = stats(client, provider_id=identifier, source=source)
    assert len(calls) == 1 and len(state["groups"]) == 1
    group = state["groups"][0]
    incoming = 19 if protocol == "anthropic" else 11
    assert group["requests"] == 1 and group["input_tokens"] == incoming and group["output_tokens"] == 7
    assert group["accuracy"] == "exact" and group["source"] == source and group["cache_read_tokens"] == 3
    cost = Decimal(incoming + 7) * Decimal("0.000000000001")
    assert Decimal(group["cost"]) == cost
    assert Decimal(state["accounts"][0]["calculated_balance"]) == 100 - cost
    assert state["accounts"][0]["forecast"]["days_remaining"] is not None
    # Inspect ONLY new numeric tables, not unrelated stored conversation data.
    with app.state.ai_registry.connect() as db:
        content = str([tuple(r) for r in db.execute("SELECT * FROM usage_events")])
    assert "Уникальный текст" not in content and "Синтетический ответ" not in content and SECRET not in content


def test_shared_balance_coefficients_adjustments_and_restart(harness):
    app, client, identifier = setup(harness)
    configure(client, identifier, "balance", "10.123456789012")
    configure(client, identifier, "coefficient", "0.1", "manual-model")
    install(app, payload("chat_completions", 2, 1))
    assert chat(client)["status"] == "ok"
    action(client, "assign", task="dialogue", provider_id=identifier, revision=1,
           model_id="model-two", confirmed=True)
    configure(client, identifier, "coefficient", "0.2", "model-two")
    chat(client)
    state = stats(client)
    assert Decimal(state["accounts"][0]["calculated_balance"]) == Decimal("9.223456789012")
    configure(client, identifier, "top_up", "2")
    assert Decimal(stats(client)["accounts"][0]["calculated_balance"]) == Decimal("11.223456789012")
    configure(client, identifier, "balance", "4")
    assert stats(client)["accounts"][0]["calculated_balance"] == "4"
    assert len(stats(client)["groups"]) == 2 and len(stats(client)["adjustments"]) == 3
    # Coefficient changes price future requests only.
    configure(client, identifier, "coefficient", "1", "model-two")
    assert sum(Decimal(g["cost"]) for g in stats(client)["groups"]) == Decimal("0.9")
    assert stats(client, model_id="model-two")["groups"][0]["requests"] == 1
    assert stats(client, task="memory")["groups"] == []
    assert stats(client, until="2000-01-01T00:00:00Z")["groups"] == []
    restarted = create_app(Settings(), session_token="a" * 64, database_path=app.state.store.path)
    with TestClient(restarted) as second:
        assert stats(second)["groups"] == stats(client)["groups"]
        assert stats(second)["accounts"][0]["calculated_balance"] == "4"


@pytest.mark.parametrize("value", ["NaN", "Infinity", "-1", "1e3", "1000000000001", "0.0000000000001", 1, True])
def test_decimal_validation_and_auth(harness, value):
    _, client, identifier = setup(harness)
    response = client.post(ROOT + "/configure", headers=OWNER, json={"provider_id": identifier, "op": "balance", "value": value})
    assert response.status_code == 422 and response.json() == {"status": "invalid_request"}
    assert client.get(ROOT).status_code == 401
    assert client.get(ROOT, headers=RELAY).status_code == 403
    assert client.get(ROOT, headers={**OWNER, "Origin": "null"}).status_code == 403
    assert stats(client)["accounts"] == []


def test_fresh_migration_missing_config_and_unknown_remainder(harness):
    app, client, identifier = setup(harness)
    registry = app.state.ai_registry
    registry.initialize()
    registry.initialize()
    assert stats(client)["accounts"] == stats(client)["coefficients"] == stats(client)["groups"] == []
    install(app, payload("chat_completions"))
    chat(client)
    assert stats(client)["accounts"] == []
    configure(client, identifier, "balance", "50")
    chat(client)
    account = stats(client)["accounts"][0]
    assert account["accuracy"] == "unknown" and account["unpriced_requests"] == 1
    configure(client, identifier, "coefficient", "0.1", "manual-model")
    configure(client, identifier, "top_up", "5")
    assert stats(client)["accounts"][0]["accuracy"] == "unknown"
    assert stats(client)["accounts"][0]["forecast"]["days_remaining"] is None
    configure(client, identifier, "balance", "40")
    assert stats(client)["accounts"][0]["accuracy"] == "exact"
    assert stats(client)["groups"][0]["requests"] == 2
    assert client.get(ROOT, headers=OWNER, params={"since": "bad"}).status_code == 422


def test_current_balance_limit_and_registry_model_only(harness):
    app, client, identifier = setup(harness)
    configure(client, identifier, "balance", "1000000000000")
    configure(client, identifier, "coefficient", "1", "manual-model")
    install(app, payload("chat_completions", 2, 1))
    chat(client)
    configure(client, identifier, "top_up", "3")
    assert stats(client)["accounts"][0]["calculated_balance"] == "1000000000000"
    for op, value, model, expected in [("top_up", "1", "", "balance_limit"),
                                        ("coefficient", "1", "invented-model", "model_not_registered")]:
        response = client.post(ROOT + "/configure", headers=OWNER,
                               json={"provider_id": identifier, "op": op, "value": value, "model_id": model})
        assert response.json()["status"] == expected
    assert len(stats(client)["adjustments"]) == 2  # Rejected update is atomic.


@pytest.mark.parametrize("protocol", ["chat_completions", "responses", "anthropic"])
@pytest.mark.parametrize("invalid", [None, -1, True, "12", 10**13])
def test_estimated_invalid_or_missing_usage(harness, protocol, invalid):
    app, client, identifier = setup(harness, protocol)
    configure(client, identifier, "balance", "50")
    configure(client, identifier, "coefficient", "0.01", "manual-model")
    data = payload(protocol, invalid, invalid)
    if invalid is None:
        data.pop("usage")
    install(app, data)
    assert chat(client)["status"] == "ok"
    state = stats(client)
    assert state["groups"][0]["accuracy"] == state["accounts"][0]["accuracy"] == "estimated"
    assert state["groups"][0]["input_tokens"] > 0 and state["groups"][0]["output_tokens"] > 0


def test_inline_and_separate_memory_count_only_actual_requests(harness):
    app, client, identifier = setup(harness)
    install(app, payload("chat_completions"))
    client.put("/internal/memory/automatic", headers=OWNER, json={"enabled": True})
    assert chat(client, "Я люблю фотографию")["status"] == "ok"
    assert stats(client)["groups"][0]["requests"] == 1  # Inline shares dialogue response.
    assign(client, identifier, task="memory")
    assert chat(client, "Я люблю фотографию")["status"] == "ok"
    app.state.ai_registry.memory_jobs.pending.join()
    assert {g["task"]: g["requests"] for g in stats(client)["groups"]} == {"dialogue": 2, "memory": 1}
    action(client, "assign", task="memory", confirmed=True)
    chat(client, "Я люблю фотографию")
    assert {g["task"]: g["requests"] for g in stats(client)["groups"]} == {"dialogue": 3, "memory": 1}
    # A local memory command does not invoke inference.
    chat(client, "Что ты обо мне знаешь?")
    assert sum(g["requests"] for g in stats(client)["groups"]) == 4


def test_duplicates_are_attempt_scoped_and_balances_independent(harness):
    app, client, identifier = setup(harness)
    other = create(client)
    configure(client, identifier, "balance", "100")
    configure(client, other, "balance", "200")
    configure(client, identifier, "coefficient", "1", "manual-model")
    class DuplicateAdapter:
        def request(self, *args, **kwargs):
            for _ in range(2):
                observe("chat_completions", payload("chat_completions", 2, 1), event_id="same-attempt")
            return {"text": "Ответ", "tools": []}
    app.state.ai_registry.adapter_factory = lambda *args: DuplicateAdapter()
    chat(client)
    state = stats(client)
    assert state["groups"][0]["requests"] == 1
    assert {a["provider_id"]: Decimal(a["calculated_balance"]) for a in state["accounts"]} == {identifier: 97, other: 200}
    # Same provider response IDs on two actual requests must not suppress either.
    data = payload("chat_completions", 2, 1)
    data["id"] = "provider-reuses-id"
    install(app, data)
    chat(client)
    chat(client)
    assert stats(client)["groups"][0]["requests"] == 3


@pytest.mark.parametrize("status", [200, 429])
def test_error_and_tool_paths_keep_confirmed_usage(harness, status):
    app, client, identifier = setup(harness)
    configure(client, identifier, "balance", "100")
    configure(client, identifier, "coefficient", "1", "manual-model")
    data = payload("chat_completions", 2, 1)
    if status == 200:
        data["choices"][0]["message"] = {"tool_calls": [{"function": {"name": "unexecuted", "arguments": "{}"}}]}
        data["choices"][0]["finish_reason"] = "tool_calls"
    install(app, data, status)
    assert chat(client)["status"] in {"unexpected_tool_call", "rate_limited"}
    assert stats(client)["accounts"][0]["calculated_balance"] == "97"
    # Without usage an error is unknown, never a successful text estimate.
    install(app, {"error": {"message": "no charge information"}}, 500)
    chat(client)
    assert stats(client)["accounts"][0]["accuracy"] == "unknown"


@pytest.mark.parametrize("protocol", ["chat_completions", "responses", "anthropic"])
@pytest.mark.parametrize("complete", [True, False])
def test_stream_usage_cumulative_not_added(harness, protocol, complete):
    app, client, identifier = setup(harness, protocol, streaming=True)
    configure(client, identifier, "balance", "100")
    configure(client, identifier, "coefficient", "1", "manual-model")
    if protocol == "chat_completions":
        events = [{"choices": [{"delta": {"content": "Синтетический ответ"}, "finish_reason": "stop"}], "usage": payload(protocol, 2, 1)["usage"]},
                  {"choices": [], "usage": payload(protocol, 2, 1)["usage"]}]
        tail = "data: [DONE]\n\n" if complete else ""
    elif protocol == "responses":
        events = [{"type": "response.output_text.delta", "delta": "Синтетический ответ"},
                  {"type": "response.completed", "response": payload(protocol, 2, 1)}]
        if not complete:
            events.pop()
        tail = ""
    else:
        events = [{"type": "message_start", "message": {"usage": {"input_tokens": 2, "output_tokens": 0,
                    "cache_read_input_tokens": 3, "cache_creation_input_tokens": 5}}},
                  {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "Синтетический ответ"}},
                  {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 1}},
                  {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 1}}]
        if complete:
            events.append({"type": "message_stop"})
        tail = ""
    body = "".join("data: " + json.dumps(e) + "\n\n" for e in events) + tail
    app.state.ai_registry.adapter_factory = lambda p, base: adapter(p, lambda _: httpx.Response(200, content=body.encode()))
    response = chat(client)
    assert (response["status"] == "ok") == complete
    group = stats(client)["groups"][0]
    assert group["requests"] == 1
    if complete or protocol != "responses":
        assert group["accuracy"] == "exact" and group["output_tokens"] == 1
        assert group["input_tokens"] == (10 if protocol == "anthropic" else 2)
    else:
        assert group["accuracy"] == "unknown" and group["cost"] is None


def test_actual_probe_only_and_no_inference_on_context_rejection(harness):
    app, client, identifier = setup(harness)
    calls = install(app, payload("chat_completions"))
    action(client, "probe", provider_id=identifier, revision=1, model_id="probe-model", confirmed=False)
    assert stats(client)["groups"] == [] and calls == []
    action(client, "probe", provider_id=identifier, revision=1, model_id="probe-model", confirmed=True)
    assert stats(client)["groups"][0]["task"] == "probe"
    assign(client, identifier, context_tokens=1025)
    assert chat(client)["status"] == "model_context_too_small"
    assert len(calls) == 1 and stats(client)["groups"][0]["requests"] == 1


def test_timeout_uncertainty_and_stream_start_not_final(harness):
    app, client, identifier = setup(harness, "anthropic", streaming=True)
    configure(client, identifier, "balance", "100")
    configure(client, identifier, "coefficient", "1", "manual-model")
    start = {"type": "message_start", "message": {"usage": {"input_tokens": 9, "output_tokens": 0}}}
    body = "data: " + json.dumps(start) + "\n\n"
    app.state.ai_registry.adapter_factory = lambda p, base: adapter(p, lambda _: httpx.Response(200, content=body.encode()))
    assert chat(client)["status"] == "invalid_stream"
    group = stats(client)["groups"][0]
    assert group["accuracy"] == "unknown" and group["input_tokens"] == 9 and group["output_tokens"] is None
    def timeout(request):
        raise httpx.ReadTimeout("synthetic timeout", request=request)
    app.state.ai_registry.adapter_factory = lambda p, base: adapter(p, timeout)
    assert chat(client)["status"] == "timeout"
    state = stats(client)
    assert state["groups"][0]["requests"] == 2 and state["groups"][0]["cost"] is None
    assert state["accounts"][0]["accuracy"] == "unknown"


def test_failed_response_stream_can_still_confirm_expense(harness):
    app, client, identifier = setup(harness, "responses", streaming=True)
    configure(client, identifier, "balance", "100")
    configure(client, identifier, "coefficient", "1", "manual-model")
    final = payload("responses", 2, 1)
    final["status"] = "incomplete"
    body = "data: " + json.dumps({"type": "response.incomplete", "response": final}) + "\n\n"
    app.state.ai_registry.adapter_factory = lambda p, base: adapter(p, lambda _: httpx.Response(200, content=body.encode()))
    assert chat(client)["status"] == "invalid_stream"
    state = stats(client)
    assert state["groups"][0]["accuracy"] == "exact" and state["groups"][0]["requests"] == 1
    assert state["accounts"][0]["calculated_balance"] == "97"


def test_tts_and_public_app_excluded_from_token_accounting(harness):
    app, client, identifier = setup(harness)
    configure(client, identifier, "balance", "100")
    configure(client, identifier, "coefficient", "1", "manual-model")
    assert stats(client)["tts_accounting"] == "separate_voice_ledger"
    assert stats(client)["groups"] == []
    with TestClient(create_app(Settings())) as public:
        assert public.get(ROOT).status_code == 404


def test_legacy_cloud_and_local_never_debit_cloud_for_ollama(harness, monkeypatch):
    app, client, _ = harness
    action(client, "migrate", legacy={"starimg_model": "old-model", "ollama_model": "local-model"})
    configure(client, "legacy_starimg", "balance", "100")
    configure(client, "legacy_starimg", "coefficient", "1", "old-model")
    configure(client, "legacy_ollama", "balance", "200")
    configure(client, "legacy_ollama", "coefficient", "1", "local-model")
    original_client = httpx.Client
    seen = []
    def handler(request):
        seen.append(request.url.path)
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "local-model", "details": {"format": "gguf"}}]})
        if request.url.path == "/api/show":
            return httpx.Response(200, json={"details": {"format": "gguf"}})
        if request.url.path == "/api/chat":
            return httpx.Response(200, json={"message": {"content": "Ответ"}, "prompt_eval_count": 20, "eval_count": 4})
        return httpx.Response(200, json=payload("chat_completions", 2, 1))
    monkeypatch.setattr(provider.httpx, "Client", lambda **kw: original_client(transport=httpx.MockTransport(handler)))
    action(client, "assign", task="dialogue", provider_id="legacy_starimg", revision=1, model_id="old-model", confirmed=True)
    assert chat(client)["status"] == "ok"
    action(client, "assign", task="dialogue", provider_id="legacy_ollama", revision=1, model_id="local-model", confirmed=True)
    assert chat(client)["status"] == "ok"
    state = stats(client)
    assert {a["provider_id"]: a["calculated_balance"] for a in state["accounts"]} == {"legacy_starimg": "97", "legacy_ollama": "200"}
    local = next(g for g in state["groups"] if g["local"])
    assert local["input_tokens"] == 20 and local["output_tokens"] == 4 and local["cost"] is None
    assert len(seen) == 4  # Tags/show are not inference requests.


def test_preexisting_sqlite_additive_migration(db_path):
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(db_path) as db:
        db.execute("CREATE TABLE untouched(value INTEGER)")
        db.execute("INSERT INTO untouched VALUES(42)")
    registry = Registry(db_path)
    registry.initialize()
    registry.initialize()
    with registry.connect() as db:
        assert db.execute("SELECT value FROM untouched").fetchone()[0] == 42
        assert db.execute("SELECT COUNT(*) FROM usage_accounts").fetchone()[0] == 0

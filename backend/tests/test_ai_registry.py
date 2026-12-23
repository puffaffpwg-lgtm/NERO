"""Mock endpoint contract tests. No credentials, real network, voices or models."""
import json
import sqlite3
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from nero_backend import provider
from nero_backend.ai_adapters import Adapter, AdapterError, build_payload, normalize_base_url
from nero_backend.ai_registry import ManageAction, ProviderDraft
from nero_backend.ai_speech import SpeechAdapter
from nero_backend.app import create_app
from nero_backend.config import Settings

OWNER = {"Authorization": "Bearer " + "a" * 64}
RELAY = {"Authorization": "Bearer " + "b" * 64}
ROOT = "/internal/ai"
SECRET = "never-print-or-store-this-test-credential"
BASE = "https://mock-provider.example/v1"


def result(protocol, text="Ответ"):
    if protocol == "chat_completions":
        return {"choices": [{"message": {"content": text}, "finish_reason": "stop"}]}
    if protocol == "responses":
        return {"status": "completed", "output": [{"type": "message", "content": [{"type": "output_text", "text": text}]}]}
    return {"content": [{"type": "text", "text": text}], "stop_reason": "end_turn"}


def adapter(protocol, handler):
    return Adapter(protocol, BASE, client_factory=lambda: httpx.Client(transport=httpx.MockTransport(handler)), guard=lambda _: None)


@pytest.fixture
def harness(db_path, monkeypatch):
    app = create_app(Settings(), session_token="a" * 64, relay_token="b" * 64, database_path=db_path)
    calls = []
    def handler(request):
        calls.append(request)
        if request.method == "GET":
            return httpx.Response(200, json={"data": [{"id": "model-one"}, {"id": "model-two"}]})
        return httpx.Response(200, json=result("chat_completions"))
    app.state.ai_registry.adapter_factory = lambda protocol, base: Adapter(protocol, base,
        client_factory=lambda: httpx.Client(transport=httpx.MockTransport(handler)), guard=lambda _: None)
    monkeypatch.setattr(provider, "read_key", lambda source="starimg": SECRET)
    with TestClient(app) as client:
        yield app, client, calls


def action(client, op, **values):
    response = client.post(ROOT + "/action", headers=OWNER, json={"op": op, **values})
    assert response.status_code == 200, response.text
    return response.json()


def create(client, **values):
    response = action(client, "create", profile={"name": "Mock AI", "base_url": BASE, "chat_protocol": "chat_completions", **values})
    assert response["status"] == "ok"
    return response["provider_id"]


def assign(client, identifier, task="dialogue", **values):
    return action(client, "assign", task=task, provider_id=identifier, revision=1,
                  model_id="manual-model", confirmed=True, **values)


@pytest.mark.parametrize("url,normalized", [
    ("https://gateway.example", "https://gateway.example/v1"),
    ("https://GATEWAY.example:443/v1/", "https://gateway.example/v1"),
    ("https://gateway.example/v1/chat/completions", "https://gateway.example/v1"),
    ("https://gateway.example/api/v1/responses", "https://gateway.example/api/v1"),
    ("https://gateway.example/v1/messages", "https://gateway.example/v1"),
    ("https://gateway.example/v1/models", "https://gateway.example/v1"),
    ("http://127.0.0.1:8080/v1", "http://127.0.0.1:8080/v1"),
])
def test_base_normalization(url, normalized):
    assert normalize_base_url(url) == normalized


@pytest.mark.parametrize("url", ["file:///secret", "http://gateway.example/v1", "https://key@host.example/v1",
    "https://host.example/v1?api_key=secret", "https://host.example/#secret", "https://127.0.0.2/v1", "https://10.0.0.1/v1",
    "https://169.254.169.254/v1", "https://host.internal/v1", "https://host.example/a/../v1", "https://host.example/%2e%2e/v1", "https://host.example\\evil", "https://host.example:0/v1"])
def test_unsafe_base_urls_rejected(url):
    with pytest.raises(ValueError):
        normalize_base_url(url)


@pytest.mark.parametrize("protocol,path", [("chat_completions", "/v1/chat/completions"), ("responses", "/v1/responses"), ("anthropic", "/v1/messages")])
def test_actual_protocol_requests_and_schemas(protocol, path):
    def endpoint(request):
        assert request.url.path == path
        data = json.loads(request.content)
        assert data["model"] == "explicit-model"
        if protocol == "anthropic":
            assert request.headers["x-api-key"] == SECRET
            assert data["system"] == "Personality"
            assert data["messages"] == [{"role": "user", "content": "Вопрос"}]
        elif protocol == "responses":
            assert request.headers["authorization"] == "Bearer " + SECRET
            assert data["instructions"] == "Personality" and data["store"] is False
            assert data["input"][-1]["content"] == "Вопрос"
        else:
            assert data["messages"][0] == {"role": "system", "content": "Personality"}
        return httpx.Response(200, json=result(protocol))
    response = adapter(protocol, endpoint).request(SECRET, model="explicit-model",
        messages=[{"role": "system", "content": "Personality"}, {"role": "user", "content": "Вопрос"}])
    assert response == {"text": "Ответ", "tools": []}


@pytest.mark.parametrize("protocol", ["chat_completions", "responses", "anthropic"])
def test_streaming_complete_and_partial_error_cases(protocol):
    if protocol == "chat_completions":
        events = [{"choices": [{"index": 0, "delta": {"content": "Ответ"}, "finish_reason": None}]},
                  {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}]
        body = "".join("data: " + json.dumps(item) + "\n\n" for item in events) + "data: [DONE]\n\n"
    elif protocol == "responses":
        events = [{"type": "response.output_text.delta", "delta": "Ответ"},
                  {"type": "response.completed", "response": result(protocol)}]
        body = "".join("data: " + json.dumps(item) + "\n\n" for item in events)
    else:
        events = [{"type": "content_block_delta", "delta": {"type": "text_delta", "text": "Ответ"}},
                  {"type": "message_delta", "delta": {"stop_reason": "end_turn"}}, {"type": "message_stop"}]
        body = "".join("event: message\ndata: " + json.dumps(item) + "\n\n" for item in events)
    request = lambda response_body: adapter(protocol, lambda _: httpx.Response(200, headers={"content-type": "text/event-stream"}, content=response_body.encode())).request(SECRET, model="m", messages=[{"role": "user", "content": "Hi"}], stream=True)
    assert request(body)["text"] == "Ответ"
    with pytest.raises(AdapterError, match="invalid_stream"):
        request("data: " + json.dumps(events[0]) + "\n\n")
    with pytest.raises(AdapterError, match="invalid_stream"):
        request("data: " + json.dumps(events[0]) + "\n\ndata: {\"type\":\"error\",\"error\":{\"message\":\"" + SECRET + "\"}}\n\n")


@pytest.mark.parametrize("status", [301, 302, 307, 401, 403, 429, 500])
def test_errors_never_follow_redirect_or_expose_secret(status):
    calls = []
    def endpoint(request):
        calls.append(request)
        return httpx.Response(status, headers={"location": "https://unexpected.example/v1"}, text=SECRET)
    with pytest.raises(AdapterError) as error:
        adapter("chat_completions", endpoint).request(SECRET, model="m", messages=[{"role": "user", "content": "Hi"}])
    assert SECRET not in str(error.value) and len(calls) == 1


def test_dns_destination_is_checked_before_transport():
    calls = []
    def denied(_):
        raise AdapterError("unsafe_destination")
    client = Adapter("chat_completions", BASE, client_factory=lambda: calls.append(1), guard=denied)
    with pytest.raises(AdapterError, match="unsafe_destination"):
        client.request(SECRET)
    assert not calls


def test_catalog_cache_does_not_infer_capabilities_and_manual_ids_work(harness):
    app, client, calls = harness
    identifier = create(client)
    app.state.ai_registry.bind_key(identifier, 1)
    denied = action(client, "catalog", provider_id=identifier, revision=1)
    assert denied["status"] == "network_consent_required" and not calls
    catalog = action(client, "catalog", provider_id=identifier, revision=1, confirmed=True)
    assert catalog["models"] == ["model-one", "model-two"] and catalog["latency_ms"] >= 0
    assert catalog["state"]["checks"] == []
    assert action(client, "cached_catalog", provider_id=identifier, revision=1)["models"] == catalog["models"]
    assert len(calls) == 1
    assert assign(client, identifier)["status"] == "ok"
    response = client.post("/internal/provider/chat", headers=OWNER, json={"provider": "registered", "model_id": "configured-route", "messages": [{"role": "user", "content": "Вопрос"}]})
    assert response.json()["text"] == "Ответ"
    assert json.loads(calls[-1].content)["model"] == "manual-model"
    assert SECRET not in client.get(ROOT, headers=OWNER).text
    assert SECRET.encode() not in app.state.store.path.read_bytes()


def test_host_change_invalidates_key_consent_catalog_and_checks(harness):
    app, client, calls = harness
    identifier = create(client)
    app.state.ai_registry.bind_key(identifier, 1)
    assign(client, identifier)
    changed = action(client, "update", provider_id=identifier, revision=1, confirmed=True,
        profile={"name": "New host", "base_url": "https://different.example/v1", "chat_protocol": "chat_completions"})
    assert changed["status"] == "ok"
    assert not changed["state"]["providers"][0]["credential_bound"]
    with pytest.raises(AdapterError, match="route_consent_required"):
        app.state.ai_registry.resolve("dialogue")
    assert action(client, "catalog", provider_id=identifier, revision=2, confirmed=True)["status"] == "key_unavailable"
    assert not calls


def test_fresh_migration_and_user_migration_are_non_destructive_and_idempotent(harness):
    app, client, calls = harness
    app.state.store.append([{"role": "user", "content": "Existing history"}])
    fresh = action(client, "migrate", legacy={})
    assert {row["legacy"] for row in fresh["state"]["providers"]} == {"qwen", "ollama"}
    assert all(not row["model_id"] and not row["voice_id"] for row in fresh["state"]["providers"])
    assert all(not route["enabled"] for route in fresh["state"]["routes"])
    repeated = action(client, "migrate", legacy={"starimg_model": "must-not-overwrite"})
    assert repeated["state"]["providers"] == fresh["state"]["providers"]
    assert not calls
    assert "Existing history" in str(app.state.store.recent())


def test_existing_profile_migration_retains_current_ids_without_assigning_new_routes(harness):
    _, client, calls = harness
    migrated = action(client, "migrate", legacy={"provider": "starimg", "starimg_model": "saved-model", "speech_provider": "elevenlabs", "eleven_voice": "savedvoice", "eleven_model": "saved-model-tts"})
    assert migrated["state"]["routes"] == []
    assert any(row["voice_id"] == "savedvoice" for row in migrated["state"]["providers"])
    assert any(row["model_id"] == "saved-model" for row in migrated["state"]["providers"])
    assert not calls


def test_delete_assigned_profile_disables_route_without_fallback(harness, monkeypatch):
    _, client, calls = harness
    identifier = create(client)
    assign(client, identifier)
    assert action(client, "delete", provider_id=identifier, revision=1)["status"] == "delete_confirmation_required"
    assert action(client, "delete", provider_id=identifier, revision=1, confirmed=True)["status"] == "ok"
    monkeypatch.setattr(provider, "chat", lambda _: pytest.fail("Hidden fallback"))
    response = client.post("/internal/provider/chat", headers=OWNER, json={"model_id": "old-model", "messages": [{"role": "user", "content": "Hi"}]})
    assert response.json()["status"] == "route_not_configured" and not calls


def test_registry_is_owner_only_and_validation_does_not_echo_secrets(harness):
    _, client, _ = harness
    assert client.get(ROOT).status_code == 401
    assert client.get(ROOT, headers=RELAY).status_code == 403
    assert client.post(ROOT + "/action", headers=RELAY, json={"op": "migrate", "legacy": {}}).status_code == 403
    assert client.get(ROOT, headers={**OWNER, "Origin": "tauri://localhost"}).status_code == 403
    response = client.post(ROOT + "/action", headers=OWNER, json={"op": "create", "profile": {"name": "bad", "base_url": BASE, "api_key": SECRET}})
    assert response.status_code == 422 and SECRET not in response.text


@pytest.mark.parametrize("protocol", ["elevenlabs_tts", "openai_speech"])
def test_tts_schema_and_optional_fields(protocol):
    calls = []
    def endpoint(request):
        calls.append(request)
        body = json.loads(request.content)
        if protocol == "elevenlabs_tts":
            assert request.url.path == "/v1/text-to-speech/user_voice"
            assert request.headers["xi-api-key"] == SECRET
            assert body == {"text": "Привет"}
        else:
            assert request.url.path == "/v1/audio/speech"
            assert body == {"input": "Привет", "voice": "user_voice", "model": "user-model", "response_format": "mp3"}
        return httpx.Response(200, headers={"content-type": "audio/mpeg"}, content=b"ID3" + b"\0" * 200)
    speech = SpeechAdapter(protocol, BASE, client_factory=lambda: httpx.Client(transport=httpx.MockTransport(endpoint)), guard=lambda _: None)
    audio = speech.synthesize(SECRET, "Привет", "" if protocol == "elevenlabs_tts" else "user-model", "user_voice")
    assert audio.startswith(b"ID3") and len(calls) == 1


def test_origin_scopes_cannot_send_new_host_key_to_an_inflight_old_request(harness, monkeypatch):
    from nero_backend.ai_adapters import credential_scope
    app, client, _ = harness
    registry = app.state.ai_registry
    identifier = create(client)
    registry.bind_key(identifier, 1)
    old_row = registry.get(identifier)
    assert action(client, "update", provider_id=identifier, revision=1,
        profile={"name": "New", "base_url": "https://new.example/v1", "chat_protocol": "responses"})["status"] == "ok"
    registry.bind_key(identifier, 2)
    names = []
    monkeypatch.setattr(provider, "read_key", lambda name: names.append(name) or "fake-key")
    registry.key(old_row)
    registry.key(registry.get(identifier))
    assert names == [identifier + "." + credential_scope(BASE), identifier + "." + credential_scope("https://new.example/v1")]
    assert names[0] != names[1]
    deleted = action(client, "delete", provider_id=identifier, revision=2, confirmed=True)
    assert len(deleted["credential_scopes"]) == 2


@pytest.mark.parametrize("operation", ["catalog", "probe"])
def test_inflight_old_response_cannot_verify_a_changed_provider(harness, operation):
    app, client, _ = harness
    registry = app.state.ai_registry
    identifier = create(client)
    registry.bind_key(identifier, 1)
    class ChangedAdapter:
        def request(self, *args, **kwargs):
            registry.update(ManageAction(op="update", provider_id=identifier, revision=1,
                profile=ProviderDraft(name="Changed", base_url="https://changed.example/v1", chat_protocol="responses")))
            return {"text": "OK", "tools": [], "models": ["old-model"]}
    registry.adapter_factory = lambda *args: ChangedAdapter()
    response = action(client, operation, provider_id=identifier, revision=1, model_id="test", confirmed=True)
    assert response["status"] == "configuration_changed"
    assert registry.snapshot()["checks"] == [] and registry.snapshot()["catalogs"] == []


def test_shared_llm_tts_identity_and_frozen_discord_route(harness, monkeypatch):
    app, client, calls = harness
    registry = app.state.ai_registry
    identifier = create(client, tts_protocol="elevenlabs_tts")
    registry.bind_key(identifier, 1)
    assign(client, identifier)
    assigned = assign(client, identifier, task="speech", voice_id="voice")
    route = next(row for row in assigned["state"]["routes"] if row["task"] == "speech")
    names, speech_calls = [], []
    monkeypatch.setattr(provider, "read_key", lambda name="starimg": names.append(name) or SECRET)
    def endpoint(request):
        speech_calls.append(request)
        assert json.loads(request.content)["text"] == "Ответ"
        return httpx.Response(200, headers={"content-type": "audio/mpeg"}, content=b"ID3" + b"\0" * 200)
    registry.tts_factory = lambda protocol, base: SpeechAdapter(protocol, base,
        client_factory=lambda: httpx.Client(transport=httpx.MockTransport(endpoint)), guard=lambda _: None)
    reply = client.post("/internal/discord/message", headers=RELAY, json={"user_id": "301", "server_id": "100", "channel_id": "200",
        "display_name": "Test", "source": "discord_voice", "content": "Неро, привет", "model_id": "configured-route"}).json()
    assert reply["status"] == "ok" and reply["text"] == "Ответ"
    payload = {"provider": "registered", "text": reply["text"], "voice_id": identifier, "model_id": "1_" + route["route_version"]}
    audio = client.post("/internal/discord/speech", headers=RELAY, json=payload)
    assert audio.status_code == 200 and audio.content.startswith(b"ID3")
    assert len(names) == 2 and names[0] == names[1] and len(calls) == len(speech_calls) == 1
    assign(client, identifier, task="speech", voice_id="other_voice")
    assert client.post("/internal/discord/speech", headers=RELAY, json=payload).json()["status"] == "configuration_changed"
    assert len(speech_calls) == 1
    action(client, "assign", task="speech", confirmed=True)
    assert client.post("/internal/discord/speech", headers=RELAY, json=payload).json()["status"] == "route_not_configured"


def test_separate_service_receives_only_current_turn_and_failure_preserves_answer(harness):
    import threading
    app, client, _ = harness
    registry = app.state.ai_registry
    identifier = create(client)
    registry.bind_key(identifier, 1)
    assign(client, identifier)
    assign(client, identifier, task="memory")
    client.put("/internal/memory/automatic", headers=OWNER, json={"enabled": True})
    calls = []
    finished = threading.Event()
    class ServiceAdapter:
        def request(self, *args, **kwargs):
            calls.append(kwargs)
            if len(calls) == 2:
                assert len(kwargs["messages"]) == 2
                assert "OLD PRIVATE CONTEXT" not in str(kwargs)
                finished.set()
                raise AdapterError("network_error")
            return {"text": "Обычный ответ", "tools": []}
    registry.adapter_factory = lambda *args: ServiceAdapter()
    response = client.post("/internal/provider/chat", headers=OWNER, json={"provider": "registered", "model_id": "configured-route",
        "messages": [{"role": "user", "content": "OLD PRIVATE CONTEXT"}, {"role": "assistant", "content": "History"},
            {"role": "user", "content": "Я люблю фотографию"}]}).json()
    assert response == {"status": "ok", "text": "Обычный ответ"}
    assert finished.wait(2) and len(calls) == 2
    action(client, "assign", task="memory", confirmed=True)
    calls.clear()
    assert client.post("/internal/provider/chat", headers=OWNER, json={"model_id": "configured-route", "messages": [{"role": "user", "content": "Я люблю фотографию"}]}).json()["text"] == "Обычный ответ"
    assert len(calls) == 1


def test_persistence_future_slots_disable_confirmation_and_secret_metadata(harness):
    from nero_backend.ai_registry import Registry
    app, client, _ = harness
    identifier = create(client)
    assign(client, identifier)
    restarted = Registry(app.state.store.path)
    restarted.initialize()
    assert restarted.resolve("dialogue")[1]["model_id"] == "manual-model"
    assert action(client, "assign", task="dialogue")["status"] == "route_confirmation_required"
    for task in ("image_generation", "image_edit", "vision"):
        assert assign(client, identifier, task=task)["status"] == "unsupported"
    key = "sk-" + "x" * 30
    for field in ("name", "model_id", "voice_id", "base_url"):
        draft = {"name": "Safe", "base_url": BASE, "chat_protocol": "responses", field: key if field != "base_url" else BASE + "/" + key}
        response = client.post(ROOT + "/action", headers=OWNER, json={"op": "create", "profile": draft})
        assert response.status_code == 422 and key not in response.text
    assert key.encode() not in app.state.store.path.read_bytes()


@pytest.mark.parametrize("address", ["10.1.1.1", "127.0.0.1", "169.254.169.254", "::1"])
def test_dns_private_addresses_rejected_before_credentials_are_sent(monkeypatch, address):
    import socket
    from nero_backend.ai_adapters import destination_guard
    monkeypatch.setattr(socket, "getaddrinfo", lambda *args, **kwargs: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, 443))])
    with pytest.raises(AdapterError, match="unsafe_destination"):
        destination_guard(BASE)


@pytest.mark.parametrize("protocol", ["chat_completions", "responses", "anthropic"])
def test_tool_probe_requires_actual_call_and_vision_uses_synthetic_input(harness, protocol):
    app, client, _ = harness
    identifier = create(client, chat_protocol=protocol)
    registry = app.state.ai_registry
    registry.bind_key(identifier, 1)
    seen = []
    def endpoint(request):
        data = json.loads(request.content)
        seen.append(data)
        return httpx.Response(200, json=result(protocol, "OK"))
    registry.adapter_factory = lambda proto, base: adapter(proto, endpoint)
    failed = action(client, "probe", provider_id=identifier, revision=1, model_id="test", capability="tools", confirmed=True)
    assert failed["status"] == "capability_not_confirmed" and seen[0]["tools"]
    accepted = action(client, "probe", provider_id=identifier, revision=1, model_id="test", capability="vision", confirmed=True)
    assert accepted["status"] == "verified"
    assert "image" in json.dumps(seen[1]) and ("base64" in json.dumps(seen[1]))


@pytest.mark.parametrize("status,code", [(302, "redirect_denied"), (402, "quota_exceeded"), (429, "rate_limited"), (500, "provider_error")])
def test_tts_errors_never_retry_forward_or_return_remote_body(status, code):
    calls = []
    def endpoint(request):
        calls.append(request)
        return httpx.Response(status, headers={"location": "https://unexpected.example"}, text=SECRET)
    speech = SpeechAdapter("openai_speech", BASE, client_factory=lambda: httpx.Client(transport=httpx.MockTransport(endpoint)), guard=lambda _: None)
    with pytest.raises(AdapterError, match=code) as exc:
        speech.synthesize(SECRET, "Привет", "model", "voice")
    assert SECRET not in str(exc.value) and len(calls) == 1


@pytest.mark.parametrize("protocol", ["chat_completions", "responses", "anthropic"])
def test_positive_tool_probe_is_protocol_evidence_only(harness, protocol):
    app, client, _ = harness
    identifier = create(client, chat_protocol=protocol)
    registry = app.state.ai_registry
    registry.bind_key(identifier, 1)
    def endpoint(request):
        body = json.loads(request.content)
        if body["model"] == "test":
            assert "nero_capability_probe" in request.content.decode()
        else:
            assert "tools" not in body  # Ordinary chat must reject unsolicited calls.
        if protocol == "chat_completions":
            data = {"choices": [{"finish_reason": "tool_calls", "message": {"tool_calls": [{"function": {"name": "nero_capability_probe", "arguments": '{"ok":true}'}}]}}]}
        elif protocol == "responses":
            data = {"status": "completed", "output": [{"type": "function_call", "name": "nero_capability_probe", "arguments": '{"ok":true}'}]}
        else:
            data = {"stop_reason": "tool_use", "content": [{"type": "tool_use", "name": "nero_capability_probe", "input": {"ok": True}}]}
        return httpx.Response(200, json=data)
    registry.adapter_factory = lambda proto, base: adapter(proto, endpoint)
    assert action(client, "probe", provider_id=identifier, revision=1, model_id="test", capability="tools", confirmed=True)["status"] == "verified"
    assert registry.snapshot()["checks"][0]["model_id"] == "test"
    assign(client, identifier)
    assert client.post("/internal/provider/chat", headers=OWNER, json={"model_id": "unused", "messages": [{"role": "user", "content": "Hi"}]}).json()["status"] == "unexpected_tool_call"


def test_malformed_provider_data_and_reflected_key_are_sanitized():
    for data in ({"choices": [None]}, result("chat_completions", SECRET)):
        with pytest.raises(AdapterError, match="invalid_response") as exc:
            adapter("chat_completions", lambda _: httpx.Response(200, json=data)).request(SECRET,
                model="test", messages=[{"role": "user", "content": "Hi"}])
        assert SECRET not in str(exc.value)
    events = [{"choices": [{"delta": {"content": "Text", "tool_calls": [{"function": {"name": "injection"}}]}, "finish_reason": "stop"}]}]
    wire = "".join("data: " + json.dumps(item) + "\n\n" for item in events) + "data: [DONE]\n\n"
    with pytest.raises(AdapterError, match="invalid_stream"):
        adapter("chat_completions", lambda _: httpx.Response(200, text=wire)).request(SECRET,
            model="test", messages=[{"role": "user", "content": "Hi"}], stream=True)


def test_mock_desktop_dialogue_to_speech_roundtrip_measurement(harness):
    """Real handler orchestration timings, zero simulated network/model delay."""
    import statistics
    app, client, _ = harness
    identifier = create(client, tts_protocol="elevenlabs_tts")
    registry = app.state.ai_registry
    registry.bind_key(identifier, 1)
    assign(client, identifier)
    assign(client, identifier, task="speech", voice_id="voice")
    registry.tts_factory = lambda proto, base: SpeechAdapter(proto, base,
        client_factory=lambda: httpx.Client(transport=httpx.MockTransport(lambda request:
            httpx.Response(200, headers={"content-type": "audio/mpeg"}, content=b"ID3" + b"\0" * 200))), guard=lambda _: None)
    chat_times, speech_times, total_times = [], [], []
    for _ in range(20):
        started = time.perf_counter()
        reply = client.post("/internal/provider/chat", headers=OWNER, json={"model_id": "configured-route", "messages": [{"role": "user", "content": "Неро, почему небо голубое?"}]}).json()
        middle = time.perf_counter()
        assert reply["status"] == "ok" and reply["text"].strip()
        audio = client.post(ROOT + "/speech", headers=OWNER, json={"text": reply["text"]})
        ended = time.perf_counter()
        assert audio.status_code == 200 and audio.content.startswith(b"ID3")
        chat_times.append((middle-started)*1000)
        speech_times.append((ended-middle)*1000)
        total_times.append((ended-started)*1000)
    for label, values in (("chat", chat_times), ("speech", speech_times), ("total", total_times)):
        print(f"MOCK_ONLY {label}: n=20 p50={statistics.median(values):.2f}ms p95={sorted(values)[18]:.2f}ms max={max(values):.2f}ms")


def test_legacy_tts_requirements_validated_without_loading_models_or_network(harness):
    app, client, calls = harness
    action(client, "migrate", legacy={"speech_provider": "elevenlabs", "eleven_voice": "savedVoice", "eleven_model": "saved-model"})
    assert assign(client, "legacy_elevenlabs", task="speech")["status"] == "voice_and_model_required"
    assert assign(client, "legacy_elevenlabs", task="speech", voice_id="savedVoice")["status"] == "ok"
    assert assign(client, "legacy_qwen", task="speech", voice_id="invalid")["status"] == "invalid_voice"
    assert assign(client, "legacy_qwen", task="speech", voice_id="nero")["status"] == "ok"
    response = client.post("/internal/discord/speech", headers=RELAY, json={"provider": "registered", "text": "Hi", "voice_id": "legacy_qwen",
        "model_id": "1_" + app.state.ai_registry.resolve("speech")[1]["route_version"]})
    assert response.json()["status"] == "local_qwen_desktop_only" and not calls

def test_fresh_resellapi_jobs_profile_and_adapter(harness, monkeypatch):
    from nero_backend import resellapi
    app, client, _ = harness
    identifier = create(client, chat_protocol=None, tts_protocol="resellapi_jobs", base_url="https://resellapi.top/v1")
    assert assign(client, identifier, task="speech", voice_id="testvoice")["status"] == "ok"
    calls = []
    def jobs(payload, *, api_key=None):
        calls.append((payload, api_key))
        return "ok", b"audio"
    monkeypatch.setattr(resellapi, "synthesize", jobs)
    adapter = SpeechAdapter("resellapi_jobs", "https://resellapi.top/v1")
    assert adapter.synthesize(SECRET, "hello", "model", "voice") == b"audio"
    assert calls[0][1] == SECRET
    assert calls[0][0].model_id == "model"
    with pytest.raises(AdapterError):
        SpeechAdapter("resellapi_jobs", "https://other.example/v1")

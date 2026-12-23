import httpx
import pytest
from fastapi.testclient import TestClient

from nero_backend import provider
from nero_backend.app import create_app
from nero_backend.config import Settings


def test_chat_success(monkeypatch):
    import json
    def handler(request):
        body = json.loads(request.content)
        assert body["messages"] == [{"role": "user", "content": "Привет"}]
        assert body["stream"] is False
        return httpx.Response(200, json={"choices": [{"message": {"content": "Привет!"}}]})
    mock_provider(monkeypatch, handler)
    payload = provider.ChatRequest(model_id="test-model", messages=[{"role": "user", "content": "Привет"}])
    assert provider.chat(payload) == {"status": "ok", "text": "Привет!"}


@pytest.mark.parametrize("code", [401, 403, 404, 429, 500, 302])
def test_chat_provider_error_not_exposed(monkeypatch, code):
    mock_provider(monkeypatch, lambda request: httpx.Response(code, text="private upstream details"))
    result = provider.chat(provider.ChatRequest(model_id="test-model", messages=[{"role": "user", "content": "Hi"}]))
    assert result["status"] != "ok"
    assert "private" not in str(result)


def test_chat_access_boundary(monkeypatch, db_path):
    calls = []
    monkeypatch.setattr(provider, "chat", lambda payload: calls.append(payload) or {"status": "ok", "text": "OK"})
    body = {"model_id": "test-model", "messages": [{"role": "user", "content": "Hi"}]}
    with TestClient(create_app(Settings())) as client:
        assert client.post("/internal/provider/chat", json=body).status_code == 404
    with TestClient(create_app(Settings(), session_token="a" * 64, database_path=db_path)) as client:
        assert client.post("/internal/provider/chat", json=body).status_code == 401
        headers = {"Authorization": "Bearer " + "a" * 64}
        assert client.post("/internal/provider/chat", headers={**headers, "Origin": "null"}, json=body).status_code == 403
        assert not calls
        assert client.post("/internal/provider/chat", headers=headers, json={**body, "messages": []}).status_code == 422
        assert client.post("/internal/provider/chat", headers=headers, json=body).json() == {"status": "ok", "text": "OK"}
        assert len(calls) == 1


def test_chat_budget_before_credentials(monkeypatch):
    monkeypatch.setattr(provider, "read_key", lambda: pytest.fail("credential read"))
    payload = provider.ChatRequest(model_id="test-model", messages=[{"role": "user", "content": "x" * 8000}] * 5)
    assert provider.chat(payload) == {"status": "message_too_large"}


def mock_provider(monkeypatch, handler):
    original = httpx.Client
    monkeypatch.setattr(provider, "read_key", lambda: "placeholder-test-only")
    monkeypatch.setattr(provider.httpx, "Client", lambda **kwargs: original(
        **kwargs, transport=httpx.MockTransport(handler)))


@pytest.mark.parametrize("code, expected", [
    (401, "invalid_key"), (403, "access_denied"), (404, "model_unavailable"),
    (429, "rate_limited"), (500, "provider_error"), (302, "provider_error"),
])
def test_errors_are_sanitized(monkeypatch, code, expected):
    mock_provider(monkeypatch, lambda request: httpx.Response(code, text="private upstream details"))
    assert provider.probe("test-model") == expected


def test_explicit_probe_payload(monkeypatch):
    import json
    calls = []
    def handler(request):
        calls.append(request)
        assert str(request.url) == "https://ai.starimg.ru/v1/chat/completions"
        assert request.headers["authorization"] == "Bearer placeholder-test-only"
        payload = json.loads(request.content)
        assert payload == {"model": "test-model", "messages": [{"role": "user", "content": "Reply OK."}],
                           "max_tokens": 1, "stream": False}
        return httpx.Response(200, json={"choices": [{"message": {"content": "OK"}}]})
    mock_provider(monkeypatch, handler)
    assert provider.probe("test-model") == "connected"
    assert len(calls) == 1


def test_bad_model_does_not_read_key(monkeypatch):
    monkeypatch.setattr(provider, "read_key", lambda: pytest.fail("Read a credential"))
    assert provider.probe("bad model\n") == "invalid_model"


def test_missing_key(monkeypatch):
    def missing():
        raise RuntimeError("private details")
    monkeypatch.setattr(provider, "read_key", missing)
    assert provider.probe("test-model") == "key_unavailable"


def test_unexpected_json(monkeypatch):
    mock_provider(monkeypatch, lambda request: httpx.Response(200, json={"error": "secret"}))
    assert provider.probe("test-model") == "provider_error"


def test_timeout_no_retry(monkeypatch):
    calls = []
    def handler(request):
        calls.append(request)
        raise httpx.ReadTimeout("private upstream details")
    mock_provider(monkeypatch, handler)
    assert provider.probe("test-model") == "network_or_protocol_error"
    assert len(calls) == 1


def test_malformed_and_oversized_responses(monkeypatch):
    mock_provider(monkeypatch, lambda request: httpx.Response(200, text="not-json"))
    assert provider.probe("test-model") == "network_or_protocol_error"
    monkeypatch.undo()
    mock_provider(monkeypatch, lambda request: httpx.Response(200, content=b"x" * 65537))
    assert provider.probe("test-model") == "provider_error"


def test_route_is_desktop_only_and_authenticated(monkeypatch, db_path):
    calls = []
    monkeypatch.setattr(provider, "probe", lambda model: calls.append(model) or "connected")
    with TestClient(create_app(Settings())) as client:
        assert client.post("/internal/provider/test", json={"model_id": "test-model"}).status_code == 404
    with TestClient(create_app(Settings(), session_token="a" * 64, database_path=db_path)) as client:
        assert client.post("/internal/provider/test", json={"model_id": "test-model"}).status_code == 401
        headers = {"Authorization": "Bearer " + "a" * 64}
        assert client.post("/internal/provider/test", headers={**headers, "Origin": "null"}, json={"model_id": "test-model"}).status_code == 403
        assert not calls
        response = client.post("/internal/provider/test", headers=headers, json={"model_id": "test-model"})
        assert response.json() == {"status": "connected"}
        assert calls == ["test-model"]

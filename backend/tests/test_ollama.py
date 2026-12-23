import httpx

from nero_backend import ollama_provider, provider


def test_local_chat_never_reads_cloud_key(monkeypatch):
    monkeypatch.setattr(provider, "read_key", lambda: (_ for _ in ()).throw(AssertionError("cloud key")))
    calls = []
    original = httpx.Client

    def handler(request):
        calls.append(str(request.url))
        assert request.url.host == "127.0.0.1"
        assert "authorization" not in request.headers
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "local:latest", "details": {"format": "gguf"}}]})
        if request.url.path == "/api/show":
            return httpx.Response(200, json={"details": {"format": "gguf"}})
        return httpx.Response(200, json={"message": {"content": "Привет!"}})

    monkeypatch.setattr(ollama_provider.httpx, "Client", lambda **kw: original(**kw, transport=httpx.MockTransport(handler)))
    result = provider.chat(provider.ChatRequest(provider="ollama", model_id="local:latest", messages=[{"role": "user", "content": "Привет"}]))
    assert result == {"status": "ok", "text": "Привет!"}
    assert len(calls) == 3


def test_cloud_tag_rejected_without_network():
    assert ollama_provider.chat("model:cloud", []) == {"status": "local_model_required"}


def test_missing_model_does_not_fallback(monkeypatch):
    original = httpx.Client
    monkeypatch.setattr(ollama_provider.httpx, "Client", lambda **kw: original(**kw, transport=httpx.MockTransport(
        lambda req: httpx.Response(200, json={"models": []})) ))
    assert ollama_provider.chat("missing:latest", []) == {"status": "model_unavailable"}

import httpx
import pytest
from fastapi.testclient import TestClient

from nero_backend.app import create_app
from nero_backend.config import Settings
from nero_backend import elevenlabs


HEADERS = {"Authorization": "Bearer " + "a" * 64}
BODY = {
    "text": "Привет! Я Неро.",
    "voice_id": "synthetic-author-default-0",
    "model_id": "synthetic-author-default-1",
}


def test_route_is_desktop_only_and_requires_auth(db_path):
    with TestClient(create_app(Settings())) as client:
        assert client.post("/internal/elevenlabs/speech", json=BODY).status_code == 404
    with TestClient(create_app(Settings(), session_token="a" * 64, database_path=db_path)) as client:
        assert client.post("/internal/elevenlabs/speech", json=BODY).status_code == 401
        assert client.post("/internal/elevenlabs/speech",
                           headers={**HEADERS, "Origin": "http://tauri.localhost"},
                           json=BODY).status_code == 403


def test_fixed_endpoint_and_audio_return(monkeypatch, db_path):
    monkeypatch.setattr(elevenlabs, "read_key",
                        lambda provider: "placeholder-key" if provider == "elevenlabs" else None)
    client_class = httpx.Client
    seen = []

    def handler(request):
        seen.append(request)
        assert str(request.url) == (
            "https://api.elevenlabs.io/v1/text-to-speech/"
            "synthetic-author-default-0?output_format=mp3_44100_128"
        )
        assert request.headers["xi-api-key"] == "placeholder-key"
        assert request.headers["accept"] == "audio/mpeg"
        assert request.content
        return httpx.Response(200, headers={"content-type": "audio/mpeg"},
                              content=b"ID3" + b"\0" * 200)

    monkeypatch.setattr(elevenlabs.httpx, "Client",
                        lambda **kw: client_class(transport=httpx.MockTransport(handler), **kw))
    with TestClient(create_app(Settings(), session_token="a" * 64, database_path=db_path)) as client:
        response = client.post("/internal/elevenlabs/speech", headers=HEADERS, json=BODY)
    assert response.status_code == 200
    assert response.headers["content-type"] == "audio/mpeg"
    assert response.content.startswith(b"ID3")
    assert len(seen) == 1


def test_bad_id_and_missing_key_do_not_call_cloud(monkeypatch):
    monkeypatch.setattr(elevenlabs, "read_key", lambda _provider: (_ for _ in ()).throw(
        AssertionError("should not read key")))
    invalid = elevenlabs.SpeechRequest(**{**BODY, "voice_id": "bad/host"})
    assert elevenlabs.synthesize(invalid)[0] == "invalid_settings"
    monkeypatch.setattr(elevenlabs, "read_key", lambda _provider: (_ for _ in ()).throw(
        RuntimeError("not stored")))
    assert elevenlabs.synthesize(elevenlabs.SpeechRequest(**BODY))[0] == "key_unavailable"


def test_quota_response_is_reported_without_exposing_provider_body(monkeypatch):
    monkeypatch.setattr(elevenlabs, "read_key", lambda _provider: "placeholder-key")
    client_class = httpx.Client
    monkeypatch.setattr(
        elevenlabs.httpx, "Client",
        lambda **kw: client_class(
            transport=httpx.MockTransport(
                lambda _request: httpx.Response(402, json={"detail": "private provider message"})
            ), **kw
        ),
    )
    assert elevenlabs.synthesize(elevenlabs.SpeechRequest(**BODY)) == ("quota_exceeded", b"")


def test_provider_rejection_diagnoses_known_fields_without_echoing_text():
    response = httpx.Response(
        400, json={"detail": {"status": "model_not_found", "message": "private message"}}
    )
    assert elevenlabs.provider_failure(response) == "model_unavailable"
    assert elevenlabs.provider_failure(httpx.Response(400, text="private message")) == "request_rejected"
    assert elevenlabs.provider_failure(httpx.Response(
        400, json={"detail": {"status": "invalid_output_format"}}
    )) == "output_format_unavailable"


def test_redirect_is_blocked_without_following_or_leaking_key(monkeypatch):
    monkeypatch.setattr(elevenlabs, "read_key", lambda _provider: "placeholder-key")
    client_class = httpx.Client
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(302, headers={"location": "https://untrusted.example/collect"})

    monkeypatch.setattr(elevenlabs.httpx, "Client", lambda **kw: client_class(
        transport=httpx.MockTransport(handler), **kw
    ))
    assert elevenlabs.synthesize(elevenlabs.SpeechRequest(**BODY)) == ("redirect_blocked", b"")
    assert len(seen) == 1


@pytest.mark.parametrize("failure", [None, "credits", "timeout"])
def test_discord_relay_uses_existing_elevenlabs_client(monkeypatch, db_path, failure):
    from nero_backend import resellapi
    original_client = httpx.Client
    seen = []

    def key(provider):
        assert provider == "elevenlabs"
        return "placeholder-key"

    def handler(request):
        seen.append(request)
        assert request.url.host == "api.elevenlabs.io"
        assert request.headers["xi-api-key"] == "placeholder-key"
        if failure == "timeout":
            raise httpx.ReadTimeout("private provider details", request=request)
        if failure == "credits":
            return httpx.Response(402, json={"detail": {"status": "insufficient_credits"}})
        return httpx.Response(200, headers={"content-type": "audio/mpeg"}, content=b"ID3" + b"\0" * 200)

    def forbidden(_payload):
        pytest.fail("ResellAPI fallback was invoked")

    monkeypatch.setattr(elevenlabs, "read_key", key)
    monkeypatch.setattr(resellapi, "synthesize", forbidden)
    monkeypatch.setattr(elevenlabs.httpx, "Client", lambda **kw: original_client(
        transport=httpx.MockTransport(handler), **kw))
    with TestClient(create_app(Settings(), session_token="a" * 64,
                               relay_token="b" * 64, database_path=db_path)) as client:
        response = client.post("/internal/discord/speech", json={**BODY, "provider": "elevenlabs"},
                               headers={"Authorization": "Bearer " + "b" * 64})
    assert response.status_code == (200 if failure is None else 400)
    if failure:
        assert response.json() == {"status": "quota_exceeded" if failure == "credits" else "network_or_protocol_error"}
    else:
        assert response.content.startswith(b"ID3")
    assert len(seen) == 1

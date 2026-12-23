import httpx
from fastapi.testclient import TestClient

from nero_backend.app import create_app
from nero_backend.config import Settings
from nero_backend import resellapi


HEADERS = {"Authorization": "Bearer " + "a" * 64}
BODY = {"text": "Привет, Неро!", "voice_id": "voice123", "model_id": "model123"}
MP3 = b"ID3" + b"\0" * 200


def test_desktop_only_and_authenticated(db_path):
    with TestClient(create_app(Settings())) as client:
        assert client.post("/internal/resellapi/speech", json=BODY).status_code == 404
    with TestClient(create_app(Settings(), session_token="a" * 64, database_path=db_path)) as client:
        assert client.post("/internal/resellapi/speech", json=BODY).status_code == 401
        assert client.post("/internal/resellapi/speech", json=BODY,
                           headers={**HEADERS, "Origin": "http://tauri.localhost"}).status_code == 403


def test_job_poll_and_audio_are_authenticated_to_fixed_host(monkeypatch, db_path):
    monkeypatch.setattr(resellapi, "read_key", lambda _: "resell_api_test")
    monkeypatch.setattr(resellapi.time, "sleep", lambda _: None)
    seen = []
    states = iter(["processing", "completed"])

    def handler(request):
        seen.append(request)
        assert request.url.host == "resellapi.top"
        assert request.headers["authorization"] == "Bearer resell_api_test"
        if request.method == "POST":
            assert request.headers["idempotency-key"].startswith("nero-voice-")
            assert request.url.path == "/v1/voices/jobs"
            assert request.content
            return httpx.Response(201, json={"id": "job-123"})
        if request.url.path == "/v1/voices/jobs/job-123":
            state = next(states)
            return httpx.Response(200, json={
                "state": state, "result": {"audio": "/v1/voices/jobs/job-123/files/combined?download=1"}
            })
        assert request.url.path == "/v1/voices/jobs/job-123/files/combined"
        return httpx.Response(200, headers={"content-type": "audio/mpeg"}, content=MP3)

    original_client = httpx.Client
    monkeypatch.setattr(resellapi.httpx, "Client",
                        lambda **kw: original_client(transport=httpx.MockTransport(handler), **kw))
    with TestClient(create_app(Settings(), session_token="a" * 64, database_path=db_path)) as client:
        response = client.post("/internal/resellapi/speech", headers=HEADERS, json=BODY)
    assert response.status_code == 200
    assert response.content == MP3
    assert len(seen) == 4


def test_untrusted_audio_url_never_receives_key(monkeypatch):
    monkeypatch.setattr(resellapi, "read_key", lambda _: "resell_api_test")
    seen = []

    def handler(request):
        seen.append(request)
        if request.method == "POST":
            return httpx.Response(201, json={"id": "job-123"})
        return httpx.Response(200, json={
            "state": "completed", "result": {"audio": "https://evil.example/steal"}
        })

    original_client = httpx.Client
    monkeypatch.setattr(resellapi.httpx, "Client",
                        lambda **kw: original_client(transport=httpx.MockTransport(handler), **kw))
    assert resellapi.synthesize(resellapi.SpeechRequest(**BODY)) == ("unsafe_audio_url", b"")
    assert len(seen) == 2
    assert all(request.url.host == "resellapi.top" for request in seen)


def test_conflict_is_not_retried(monkeypatch):
    monkeypatch.setattr(resellapi, "read_key", lambda _: "resell_api_test")
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(409)

    original_client = httpx.Client
    monkeypatch.setattr(resellapi.httpx, "Client",
                        lambda **kw: original_client(transport=httpx.MockTransport(handler), **kw))
    assert resellapi.synthesize(resellapi.SpeechRequest(**BODY)) == ("job_conflict", b"")
    assert len(seen) == 1

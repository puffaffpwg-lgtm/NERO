import pytest
from fastapi.testclient import TestClient

from nero_backend.app import create_app
from nero_backend.config import Settings


TOKEN = "a" * 64


@pytest.mark.parametrize("path", ["/health", "/ready", "/unknown"])
def test_desktop_requires_token(path, db_path):
    with TestClient(create_app(Settings(), session_token=TOKEN, database_path=db_path)) as client:
        assert client.get(path).status_code == 401
        assert client.get(path, headers={"Authorization": "Bearer wrong"}).status_code == 401


@pytest.mark.parametrize("origin", ["null", "http://tauri.localhost", "https://example.org"])
def test_desktop_rejects_browser_origin_even_with_token(origin, db_path):
    with TestClient(create_app(Settings(), session_token=TOKEN, database_path=db_path)) as client:
        response = client.get("/ready", headers={
            "Authorization": f"Bearer {TOKEN}", "Origin": origin,
        })
        assert response.status_code == 403
        assert "access-control-allow-origin" not in response.headers


def test_native_session_ready_and_different_token_rejected(db_path):
    with TestClient(create_app(Settings(), session_token=TOKEN, database_path=db_path)) as client:
        response = client.get("/ready", headers={"Authorization": f"Bearer {TOKEN}"})
        assert response.status_code == 200
        assert response.json()["status"] == "ready"
        assert TOKEN not in response.text
        assert client.get("/ready", headers={"Authorization": f"Bearer {'b' * 64}"}).status_code == 401


def test_short_session_token_rejected():
    with pytest.raises(ValueError):
        create_app(Settings(), session_token="short")

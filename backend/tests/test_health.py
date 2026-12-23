from fastapi.testclient import TestClient


def make_app(tmp_path=None):
    # Factory construction runs inside the no-network fixture.
    from nero_backend.app import create_app
    from nero_backend.config import Settings

    return create_app(Settings(), database_path=tmp_path / "test.sqlite3" if tmp_path else None)


def test_health_and_ready_after_startup():
    app = make_app()
    assert app.state.lifecycle.initialized is False
    with TestClient(app) as client:
        assert app.state.lifecycle.initialized is True
        for path, expected in (("/health", "ok"), ("/ready", "ready")):
            response = client.get(path)
            assert response.status_code == 200
            assert response.headers["content-type"] == "application/json"
            assert response.headers["cache-control"] == "no-store"
            assert response.json() == {"service": "nero-backend", "status": expected}
    assert app.state.lifecycle.initialized is False


def test_memory_store_is_local_and_crud(db_path):
    from nero_backend.storage import MessageStore
    store = MessageStore(db_path)
    store.initialize()
    store.upsert_memory("identity", "nickname", "neon_fox")
    assert store.memories()[0]["value"] == "neon_fox"
    store.upsert_memory("identity", "nickname", "night_fox")
    assert len(store.memories()) == 1
    store.delete_memory(store.memories()[0]["id"])
    assert store.memories() == []


def test_health_is_independent_of_readiness():
    app = make_app()
    # Losing readiness must not change process liveness.
    with TestClient(app) as client:
        app.state.lifecycle.initialized = False
        assert client.get("/health").status_code == 200
        response = client.get("/ready")
        assert response.status_code == 503
        assert response.json() == {"service": "nero-backend", "status": "not_ready"}


def test_before_startup_and_after_shutdown():
    app = make_app()
    client = TestClient(app)  # No context: intentionally do not run lifespan.
    try:
        assert client.get("/ready").status_code == 503
        with TestClient(app):
            assert app.state.lifecycle.initialized
        assert client.get("/ready").status_code == 503
        assert client.get("/health").status_code == 200
    finally:
        client.close()


def test_no_cors_or_extra_public_routes():
    with TestClient(make_app()) as client:
        response = client.get("/health", headers={"Origin": "https://example.org"})
        assert "access-control-allow-origin" not in response.headers
        assert client.options("/health").status_code == 405
        assert client.post("/health").status_code == 405
        for path in ("/docs", "/redoc", "/openapi.json", "/unknown", "/health/"):
            assert client.get(path).status_code == 404


def test_internal_error_does_not_expose_details():
    app = make_app()

    @app.get("/test-error")
    async def test_error():
        raise RuntimeError("private-path-and-secret")

    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get("/test-error")
        assert response.status_code == 500
        assert response.json() == {"error": "internal_error"}
        assert "private-path-and-secret" not in response.text


def test_app_instances_do_not_share_state():
    first, second = make_app(), make_app()
    with TestClient(first):
        assert first.state.lifecycle.initialized
        assert not second.state.lifecycle.initialized

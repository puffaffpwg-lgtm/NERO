import pytest
from pydantic import ValidationError

from nero_backend.config import load_settings


def test_defaults():
    settings = load_settings({})
    assert settings.host == "127.0.0.1"
    assert settings.port == 8765
    assert settings.log_level == "info"


def test_environment_overrides(monkeypatch):
    monkeypatch.setenv("NERO_BACKEND_PORT", "9876")
    # Avoid depending on the developer's other NERO settings.
    settings = load_settings({"NERO_BACKEND_PORT": "9876", "UNRELATED": "ignored"})
    assert settings.port == 9876
    monkeypatch.setattr("nero_backend.config.os.environ", {"NERO_BACKEND_PORT": "9876"})
    assert load_settings().port == 9876


@pytest.mark.parametrize("value", ["0.0.0.0", "::", "localhost", "192.168.1.2", ""])
def test_non_loopback_host_rejected(value):
    with pytest.raises(ValidationError):
        load_settings({"NERO_BACKEND_HOST": value})


@pytest.mark.parametrize("value", ["0", "65536", "-1", "text", "", "1.5"])
def test_invalid_port_rejected(value):
    with pytest.raises(ValidationError):
        load_settings({"NERO_BACKEND_PORT": value})


@pytest.mark.parametrize("values", [
    {"NERO_BACKEND_LOG_LEVEL": "debug"},
    {"NERO_BACKEND_PORRT": "8765"},
])
def test_invalid_or_unknown_settings_rejected(values):
    with pytest.raises(ValidationError):
        load_settings(values)


def test_invalid_config_cli_is_sanitized(monkeypatch, capsys):
    from nero_backend.__main__ import main

    monkeypatch.setattr("nero_backend.config.os.environ", {
        "NERO_BACKEND_HOST": "private-invalid-value",
    })
    monkeypatch.setattr("nero_backend.__main__.uvicorn.run", lambda *_a, **_k: pytest.fail("Server started"))
    assert main() == 2
    captured = capsys.readouterr()
    assert "Invalid backend configuration" in captured.err
    assert "private-invalid-value" not in captured.err
    assert "Traceback" not in captured.err


def test_entry_point_passes_safe_server_options(monkeypatch):
    from nero_backend.__main__ import main

    monkeypatch.setattr("nero_backend.config.os.environ", {})
    options = {}
    monkeypatch.setattr("nero_backend.__main__.uvicorn.run", lambda _app, **kwargs: options.update(kwargs))
    assert main() == 0
    assert options["host"] == "127.0.0.1"
    assert options["proxy_headers"] is False
    assert options["access_log"] is False
    assert options["server_header"] is False
    assert options["timeout_graceful_shutdown"] == 5

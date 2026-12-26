"""D3 synthetic transports only; no profile, keys, balances or external API."""
import json
from decimal import Decimal

import httpx
import pytest

from nero_backend.ai_speech import SpeechAdapter
from nero_backend import elevenlabs, resellapi
from nero_backend.voice_usage import scope
from test_ai_registry import harness, create, assign, action, OWNER, RELAY

TEXT = "Приватный текст 😀"
AUDIO = b"ID3" + b"x" * 120


def stats(client):
    return client.get("/internal/ai/usage", headers=OWNER).json()


def config(client, identifier, op, value, **extra):
    return client.post("/internal/ai/usage/configure", headers=OWNER, json={
        "domain": "voice", "provider_id": identifier, "op": op, "value": value,
        "unit": "credits", "basis": "sent_character", **extra})


@pytest.mark.parametrize("protocol", ["elevenlabs_tts", "openai_speech"])
@pytest.mark.parametrize("channel", ["desktop", "discord"])
@pytest.mark.parametrize("failure", [False, True])
def test_registered_actual_post_once(harness, protocol, channel, failure):
    app, client, _ = harness
    identifier = create(client, tts_protocol=protocol)
    app.state.ai_registry.bind_key(identifier, 1)
    assert assign(client, identifier, task="speech", voice_id="voice")["status"] == "ok"
    calls = []
    def endpoint(request):
        calls.append(request)
        if failure:
            raise httpx.ReadTimeout("synthetic")
        # A compatible third-party host cannot claim ElevenLabs' documented unit.
        return httpx.Response(200, content=AUDIO, headers={"content-type": "audio/mpeg", "character-cost": "9"})
    app.state.ai_registry.tts_factory = lambda p, base: SpeechAdapter(p, base,
        client_factory=lambda: httpx.Client(transport=httpx.MockTransport(endpoint)), guard=lambda _: None)
    if channel == "desktop":
        response = client.post("/internal/ai/speech", headers=OWNER, json={"text": TEXT})
    else:
        row, route = app.state.ai_registry.resolve("speech")
        response = client.post("/internal/discord/speech", headers=RELAY, json={"provider": "registered", "text": TEXT,
            "voice_id": identifier, "model_id": f"{row['revision']}_{route['route_version']}"})
    assert response.status_code == (400 if failure else 200)
    state = stats(client)
    g = state["voice"]["groups"][0]
    assert len(calls) == g["requests"] == 1
    assert g["provider_id"] == identifier and g["characters_sent"] == len(TEXT)
    assert g["source"] == ("desktop" if channel == "desktop" else "discord_voice")
    assert g["accuracy"] == ("unknown" if failure else "estimated")
    assert g["billed_characters"] is None and g["cost"] is None
    assert state["groups"] == []  # never LLM tokens
    with app.state.ai_registry.connect() as db:
        raw = str([tuple(r) for r in db.execute("SELECT * FROM voice_usage_events")])
    assert TEXT not in raw and "character-cost" not in raw and "synthetic" not in raw
    # Stale route / malformed preflight is not an attempt.
    client.post("/internal/ai/speech", headers=OWNER, json={"text": " "})
    assert stats(client)["voice"]["groups"][0]["requests"] == 1


@pytest.mark.parametrize("registered", [False, True])
@pytest.mark.parametrize("channel", ["desktop", "discord"])
@pytest.mark.parametrize("invalid_audio", [False, True])
def test_elevenlabs_exact_header_even_failed_audio(harness, monkeypatch, registered, channel, invalid_audio):
    app, client, _ = harness
    action(client, "migrate", legacy={"speech_provider": "elevenlabs", "eleven_voice": "savedVoice", "eleven_model": "saved-model"})
    monkeypatch.setattr(elevenlabs, "read_key", lambda _: "synthetic-key")
    original = httpx.Client
    calls = []
    def endpoint(request):
        calls.append(request)
        return httpx.Response(200, content=b"bad" if invalid_audio else AUDIO,
            headers={"content-type": "audio/mpeg", "character-cost": "7.5", "request-id": "never-store-remote-id"})
    monkeypatch.setattr(elevenlabs.httpx, "Client", lambda **kw: original(transport=httpx.MockTransport(endpoint)))
    if registered:
        assert assign(client, "legacy_elevenlabs", task="speech", voice_id="savedVoice")["status"] == "ok"
        route = app.state.ai_registry.resolve("speech")[1]
        path, headers, payload = "/internal/ai/speech", OWNER, {"text": TEXT}
        if channel == "discord":
            path, headers = "/internal/discord/speech", RELAY
            payload.update(provider="registered", voice_id="legacy_elevenlabs", model_id="1_" + route["route_version"])
    else:
        path, headers = ("/internal/elevenlabs/speech", OWNER) if channel == "desktop" else ("/internal/discord/speech", RELAY)
        payload = {"text": TEXT, "voice_id": "savedVoice", "model_id": "saved-model"}
        if channel == "discord":
            payload["provider"] = "elevenlabs"
    assert client.post(path, headers=headers, json=payload).status_code == (400 if invalid_audio else 200)
    g = stats(client)["voice"]["groups"][0]
    assert len(calls) == g["requests"] == 1 and g["billed_characters"] == "7.5"
    assert g["accuracy"] == "exact" and g["provider_id"] == "legacy_elevenlabs"


@pytest.mark.parametrize("registered", [False, True])
@pytest.mark.parametrize("channel", ["desktop", "discord"])
@pytest.mark.parametrize("failure", [False, True])
def test_resell_poll_download_not_counted(harness, monkeypatch, registered, channel, failure):
    app, client, _ = harness
    action(client, "migrate", legacy={"speech_provider": "resellapi", "resell_voice": "voice", "resell_model": "model"})
    if registered:
        identifier = create(client, chat_protocol=None, tts_protocol="resellapi_jobs", base_url="https://resellapi.top/v1")
        app.state.ai_registry.bind_key(identifier, 1)
        assign(client, identifier, task="speech", voice_id="voice")
    else:
        identifier = "legacy_resellapi"
    monkeypatch.setattr(resellapi, "read_key", lambda _: "resell_api_synthetic")
    monkeypatch.setattr(app.state.ai_registry, "key", lambda _: "resell_api_synthetic")
    original = httpx.Client
    calls = []
    def endpoint(request):
        calls.append(request.method)
        if request.method == "POST":
            return httpx.Response(202, json={"id": "remote-job-do-not-store", "cost": 9999})
        if "/files/" in request.url.path:
            return httpx.Response(500 if failure else 200, content=AUDIO)
        return httpx.Response(200, json={"state": "completed", "cost": 9999})
    monkeypatch.setattr(resellapi.httpx, "Client", lambda **kw: original(transport=httpx.MockTransport(endpoint)))
    payload = {"text": TEXT}
    if registered:
        path, headers = "/internal/ai/speech", OWNER
        if channel == "discord":
            row, route = app.state.ai_registry.resolve("speech")
            path, headers = "/internal/discord/speech", RELAY
            payload.update(provider="registered", voice_id=identifier, model_id=f"{row['revision']}_{route['route_version']}")
    else:
        path, headers = ("/internal/resellapi/speech", OWNER) if channel == "desktop" else ("/internal/discord/speech", RELAY)
        payload.update(voice_id="voice", model_id="model")
        if channel == "discord":
            payload["provider"] = "resellapi"
    response = client.post(path, headers=headers, json=payload)
    assert response.status_code == (400 if failure else 200), response.text
    g = stats(client)["voice"]["groups"][0]
    assert calls == ["POST", "GET", "GET"] and g["requests"] == 1
    assert g["billed_characters"] is None and g["cost"] is None
    assert g["provider_id"] == identifier
    assert g["accuracy"] == ("unknown" if failure else "estimated")


def test_units_correction_history_restart_llm_unchanged(harness):
    app, client, _ = harness
    identifier = create(client, tts_protocol="elevenlabs_tts")
    assign(client, identifier, task="speech", voice_id="voice")
    assert config(client, identifier, "balance", "100", unit="credits").json()["status"] == "ok"
    assert config(client, identifier, "coefficient", "0.1", model_id="manual-model", unit="credits", basis="billed_character").json()["status"] == "ok"
    ledger = app.state.ai_registry.voice_usage
    ledger.record(identifier, "manual-model", "desktop", "speech", "elevenlabs_tts", 10, {"completed": False, "billed_characters": "7.5"})
    state = stats(client)
    assert state["accounts"] == [] and state["coefficients"] == []
    assert Decimal(state["voice"]["accounts"][0]["calculated_balance"]) == Decimal("99.25")
    ledger.record(identifier, "manual-model", "desktop", "speech", "elevenlabs_tts", 10, {"completed": False, "billed_characters": None})
    assert stats(client)["voice"]["accounts"][0]["accuracy"] == "unknown"
    config(client, identifier, "balance", "20", unit="provider_unit")
    ledger.record(identifier, "manual-model", "desktop", "speech", "elevenlabs_tts", 10, {"completed": True, "billed_characters": "7"})
    account = stats(client)["voice"]["accounts"][0]
    assert account["calculated_balance"] == "20" and account["accuracy"] == "unknown"  # unit mismatch
    config(client, identifier, "balance", "30", unit="credits")
    ledger.initialize()  # idempotent restart migration
    assert stats(client)["voice"]["accounts"][0]["calculated_balance"] == "30"
    assert len(stats(client)["voice"]["adjustments"]) == 3
    assert config(client, identifier, "coefficient", "1", model_id="unregistered").json()["status"] == "model_not_registered"
    for extra in ({"unit": "tokens"}, {"basis": "total_tokens"}, {"value": 1}, {"value": "NaN"}):
        assert config(client, identifier, "balance", extra.pop("value", "1"), **extra).status_code == 422


def test_direct_official_adapter_exact_and_preflight(harness):
    app, client, _ = harness
    identifier = create(client)
    def endpoint(request):
        return httpx.Response(200, content=AUDIO, headers={"content-type": "audio/mpeg", "character-cost": "8"})
    adapter = SpeechAdapter("elevenlabs_tts", "https://api.elevenlabs.io/v1", guard=lambda _: None,
        client_factory=lambda: httpx.Client(transport=httpx.MockTransport(endpoint)))
    with scope(app.state.ai_registry.voice_usage, identifier):
        adapter.synthesize("synthetic", TEXT, "model", "voice")
        with pytest.raises(Exception):
            adapter.synthesize("synthetic", " ", "model", "voice")
    assert stats(client)["voice"]["groups"][0]["billed_characters"] == "8"
    assert stats(client)["voice"]["groups"][0]["requests"] == 1


def test_actual_probe_only_and_local_qwen_excluded(harness):
    app, client, _ = harness
    identifier = create(client, tts_protocol="openai_speech")
    app.state.ai_registry.bind_key(identifier, 1)
    app.state.ai_registry.tts_factory = lambda p, base: SpeechAdapter(p, base, guard=lambda _: None,
        client_factory=lambda: httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, content=AUDIO, headers={"content-type": "audio/mpeg"}))))
    assert action(client, "probe", provider_id=identifier, revision=1, capability="tts", model_id="model", voice_id="voice", confirmed=False)["status"] == "probe_confirmation_required"
    assert not stats(client)["voice"]["groups"]
    assert action(client, "probe", provider_id=identifier, revision=1, capability="tts", model_id="model", voice_id="voice", confirmed=True)["status"] == "verified"
    assert stats(client)["voice"]["groups"][0]["task"] == "probe"
    assert stats(client)["groups"] == []
    action(client, "migrate", legacy={"speech_provider": "qwen"})
    assign(client, "legacy_qwen", task="speech", voice_id="nero")
    assert client.post("/internal/ai/speech", headers=OWNER, json={"text": TEXT}).status_code == 400
    assert sum(g["requests"] for g in stats(client)["voice"]["groups"]) == 1


def test_units_explicit_auth_and_estimate_snapshot(harness):
    app, client, _ = harness
    identifier = create(client, tts_protocol="openai_speech")
    assign(client, identifier, task="speech", voice_id="voice")
    payload = {"domain": "voice", "op": "balance", "provider_id": identifier, "value": "10"}
    assert client.post("/internal/ai/usage/configure", headers=OWNER, json=payload).status_code == 422
    assert client.post("/internal/ai/usage/configure", headers=RELAY, json={**payload, "unit": "credits"}).status_code == 403
    config(client, identifier, "balance", "10")
    config(client, identifier, "coefficient", "0.01", model_id="manual-model")
    ledger = app.state.ai_registry.voice_usage
    ledger.record(identifier, "manual-model", "desktop", "speech", "openai_speech", 10, {"completed": True, "billed_characters": None})
    config(client, identifier, "coefficient", "1", model_id="manual-model")
    a = stats(client)["voice"]["accounts"][0]
    assert Decimal(a["calculated_balance"]) == Decimal("9.9") and a["accuracy"] == "estimated"
    # Historical coefficient and privacy remain numeric and independent.
    with app.state.ai_registry.connect() as db:
        e = dict(db.execute("SELECT * FROM voice_usage_events").fetchone())
    assert e["coefficient"] == "0.01" and e["basis"] == "sent_character"
    assert "text" not in e and "audio" not in e and "request_id" not in e

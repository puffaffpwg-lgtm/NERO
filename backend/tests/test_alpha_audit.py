"""Focused audit regressions; no external connections or real provider keys."""
import json
import socket
import statistics
import threading
import time

import httpx
import pytest

from test_ai_registry import harness, create, assign, action, result, OWNER, BASE, SECRET
from nero_backend.ai_adapters import Adapter, destination_guard
from nero_backend.ai_speech import SpeechAdapter
from nero_backend.memory_jobs import MemoryJobs


@pytest.mark.parametrize("protocol", ["chat_completions", "responses", "anthropic", "elevenlabs_tts", "openai_speech"])
def test_dns_rebinding_is_pinned_with_original_host_and_tls_name(monkeypatch, protocol):
    resolutions = []
    def resolve(*args, **kwargs):
        resolutions.append(args)
        address = "8.8.8.8" if len(resolutions) == 1 else "127.0.0.1"
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, 443))]
    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    def endpoint(request):
        assert request.url.host == "8.8.8.8"
        assert request.headers["host"] == "mock-provider.example"
        assert request.extensions["sni_hostname"] == "mock-provider.example"
        if protocol.endswith("tts") or protocol == "openai_speech":
            return httpx.Response(200, headers={"content-type": "audio/mpeg"}, content=b"ID3" + b"\0" * 200)
        return httpx.Response(200, json=result(protocol))
    factory = lambda: httpx.Client(transport=httpx.MockTransport(endpoint))
    if protocol.endswith("tts") or protocol == "openai_speech":
        SpeechAdapter(protocol, BASE, client_factory=factory).synthesize(SECRET, "Test", "model", "voice")
    else:
        Adapter(protocol, BASE, client_factory=factory).request(SECRET, model="model", messages=[{"role": "user", "content": "Hi"}])
    assert len(resolutions) == 1


@pytest.mark.parametrize("base,host", [("http://localhost:1234/v1", "127.0.0.1"), ("http://[::1]:1234/v1", "::1")])
def test_local_models_keep_explicit_loopback_and_port(base, host):
    def endpoint(request):
        assert request.url.host == host and request.url.port == 1234
        return httpx.Response(200, json=result("chat_completions"))
    Adapter("chat_completions", base, client_factory=lambda: httpx.Client(transport=httpx.MockTransport(endpoint))).request("",
        model="local-model", messages=[{"role": "user", "content": "Hi"}])


def test_memory_jobs_are_bounded_ordered_and_discard_pending_on_shutdown():
    jobs = MemoryJobs(capacity=1)
    entered, release = threading.Event(), threading.Event()
    completed = []
    def first():
        entered.set()
        release.wait(2)
        completed.append(1)
    assert jobs.submit(first) and entered.wait(1)
    assert jobs.submit(lambda: completed.append(2))
    assert not jobs.submit(lambda: completed.append(3)) and jobs.skipped == 1
    jobs.close()
    release.set()
    jobs.worker.join(1)
    assert completed == [1] and jobs.pending.empty()
    assert not jobs.submit(lambda: None)


def test_service_memory_response_latency_profile_and_consent_recheck(harness):
    app, client, _ = harness
    registry = app.state.ai_registry
    identifier = create(client)
    registry.bind_key(identifier, 1)
    assign(client, identifier)
    assign(client, identifier, task="memory")
    client.put("/internal/memory/automatic", headers=OWNER, json={"enabled": True})
    service_finished = threading.Event()
    class Delayed:
        def request(self, *args, **kwargs):
            if len(kwargs["messages"]) == 2 and "служебная проверка" in str(kwargs):
                time.sleep(0.2)
                service_finished.set()
            return {"text": "Ответ", "tools": []}
    registry.adapter_factory = lambda *args: Delayed()
    body = {"model_id": "configured-route", "messages": [{"role": "user", "content": "Я люблю фотографию"}]}
    scheduler = registry.memory_jobs
    class Immediate:
        stopped = threading.Event()
        def submit(self, job): job()
    measures = {}
    for label, runner in (("baseline_synchronous", Immediate()), ("bounded_background", scheduler)):
        registry.memory_jobs = runner
        values = []
        for _ in range(5):
            service_finished.clear()
            start = time.perf_counter()
            assert client.post("/internal/provider/chat", headers=OWNER, json=body).json()["text"] == "Ответ"
            values.append((time.perf_counter()-start)*1000)
            assert service_finished.wait(2)
        measures[label] = statistics.median(values)
        print(f"MEMORY_MOCK {label}: n=5 main_reply_p50={measures[label]:.2f}ms; injected_service_delay=200ms")
    assert measures["bounded_background"] < measures["baseline_synchronous"] * 0.6
    registry.memory_jobs = scheduler
    scheduler.pending.join()
    # A queued turn loses permission before execution: do not contact any provider.
    queued = []
    class Capture:
        stopped = threading.Event()
        def submit(self, job): queued.append(job)
    registry.memory_jobs = Capture()
    assert client.post("/internal/provider/chat", headers=OWNER, json=body).json()["text"] == "Ответ"
    client.put("/internal/memory/automatic", headers=OWNER, json={"enabled": False})
    service_finished.clear()
    queued.pop()()
    assert not service_finished.is_set()
    registry.memory_jobs = scheduler


def test_background_memory_persists_and_deleted_fact_is_not_recreated(harness):
    app, client, _ = harness
    registry = app.state.ai_registry
    identifier = create(client)
    registry.bind_key(identifier, 1)
    assign(client, identifier)
    assign(client, identifier, task="memory")
    client.put("/internal/memory/automatic", headers=OWNER, json={"enabled": True})
    class Facts:
        def request(self, *args, **kwargs):
            if "служебная проверка" in str(kwargs):
                candidate = {"fact":"Я люблю фотографию", "category":"preference", "source":"current_user_turn", "confidence":0.96}
                return {"text":"<<<NERO_MEMORY_V1>>>\n" + json.dumps({"candidates":[candidate]}, ensure_ascii=False) + "\n<<<END_NERO_MEMORY>>>", "tools":[]}
            return {"text":"Ответ", "tools":[]}
    registry.adapter_factory = lambda *args: Facts()
    body = {"model_id":"configured-route", "messages":[{"role":"user","content":"Я люблю фотографию"}]}
    for iteration in range(2):
        assert client.post("/internal/provider/chat", headers=OWNER, json=body).json()["text"] == "Ответ"
        registry.memory_jobs.pending.join()
        records = client.get("/internal/memory", headers=OWNER).json()
        if iteration == 0:
            assert len(records) == 1 and records[0]["capture_method"] == "automatic"
            assert client.delete("/internal/memory/"+str(records[0]["id"]), headers=OWNER).status_code == 200
        else:
            assert records == []


def test_streaming_budget_is_enforced_for_many_tiny_deltas():
    from nero_backend.ai_adapters import parse_stream, AdapterError
    wire = "".join("data: "+json.dumps({"choices":[{"delta":{"content":"x"*1000}}]})+"\n\n" for _ in range(33))
    with pytest.raises(AdapterError, match="invalid_stream"):
        parse_stream("chat_completions", httpx.Response(200, text=wire))

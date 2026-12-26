"""Local-only Ollama adapter. Fixed loopback, no redirects/proxies/cloud fallback."""
import json
import re

import httpx

BASE = "http://127.0.0.1:11434"


def read_json(client, method, path, *, payload=None):
    with client.stream(method, BASE + path, json=payload) as response:
        if response.status_code == 404:
            raise LookupError("model_unavailable")
        response.raise_for_status()
        body = bytearray()
        for chunk in response.iter_bytes():
            if len(body) + len(chunk) > 1024 * 1024:
                raise ValueError("oversized_response")
            body.extend(chunk)
        data = json.loads(body)
        if not isinstance(data, dict):
            raise ValueError("invalid_response")
        return data


def is_local(item):
    details = item.get("details")
    return (
        isinstance(details, dict) and details.get("format") == "gguf"
        and not item.get("remote_host") and not item.get("remote_model")
        and "cloud" not in str(item.get("name", "")).lower()
    )


def models():
    try:
        with httpx.Client(timeout=5, trust_env=False, follow_redirects=False) as client:
            data = read_json(client, "GET", "/api/tags")
        items = data.get("models")
        if not isinstance(items, list):
            raise ValueError("invalid_models")
        names = [item["name"] for item in items if isinstance(item, dict)
                 and is_local(item) and isinstance(item.get("name"), str)]
        return {"status": "ok", "models": names[:200]}
    except (httpx.HTTPError, ValueError, LookupError):
        return {"status": "ollama_unavailable", "models": []}


def chat(model_id, messages):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,199}", model_id):
        return {"status": "invalid_model"}
    if "cloud" in model_id.lower():
        return {"status": "local_model_required"}
    try:
        with httpx.Client(timeout=httpx.Timeout(120, connect=3), trust_env=False, follow_redirects=False) as client:
            # Require locally installed GGUF weights; never request arbitrary cloud tags.
            tags = read_json(client, "GET", "/api/tags").get("models", [])
            if not isinstance(tags, list):
                raise ValueError("invalid_models")
            installed = next((item for item in tags if isinstance(item, dict) and item.get("name") == model_id), None)
            if installed is None:
                return {"status": "model_unavailable"}
            details = read_json(client, "POST", "/api/show", payload={"model": model_id})
            if not is_local(installed) or not is_local(details):
                return {"status": "local_model_required"}
            from nero_backend.usage import received
            with received("ollama", messages, estimate=False) as report:
                data = read_json(client, "POST", "/api/chat", payload={
                    "model": model_id, "messages": messages, "stream": False,
                    "options": {"num_predict": 1024},
                })
                report(data, complete=True)
        message = data.get("message")
        text = message.get("content") if isinstance(message, dict) else None
        if not isinstance(text, str) or not text.strip() or len(text) > 32000:
            return {"status": "provider_error"}
        return {"status": "ok", "text": text}
    except LookupError:
        return {"status": "model_unavailable"}
    except httpx.TimeoutException:
        return {"status": "ollama_timeout"}
    except (httpx.HTTPError, ValueError):
        return {"status": "ollama_unavailable"}

"""Bounded protocol adapters. No retries, redirects, provider fallback or tool execution."""
import ipaddress
import base64
import json
import re
import socket
import time
from urllib.parse import urlsplit, urlunsplit

import httpx

PROTOCOLS = {"chat_completions", "responses", "anthropic"}
ENDPOINTS = {"chat_completions": "/chat/completions", "responses": "/responses", "anthropic": "/messages"}
LIMIT = 1_048_576


def looks_like_secret(value):
    return bool(re.search(r"\b(?:sk-[A-Za-z0-9_-]{20,}|resell_api_[A-Za-z0-9_-]{16,})", value))


class AdapterError(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def normalize_base_url(value):
    if not isinstance(value, str) or len(value) > 500 or value != value.strip():
        raise ValueError("invalid_base_url")
    if any(ord(c) < 33 or ord(c) > 126 for c in value) or any(c in value for c in ("\\", "%", "@")):
        raise ValueError("invalid_base_url")
    if looks_like_secret(value):
        raise ValueError("invalid_base_url")
    try:
        url = urlsplit(value)
        host, port = url.hostname, url.port
        if not host or url.query or url.fragment or url.username or url.password or not 1 <= (port if port is not None else 443) <= 65535:
            raise ValueError()
        local = host in {"localhost", "127.0.0.1", "::1"}
        if url.scheme != "https" and not (url.scheme == "http" and local):
            raise ValueError()
        if not local:
            try:
                if not ipaddress.ip_address(host).is_global:
                    raise ValueError()
            except ValueError:
                if not re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9.-]*[a-zA-Z0-9])?", host) or "." not in host or host.endswith((".local", ".localhost", ".internal")):
                    raise ValueError()
                # Numeric host spellings cannot evade the IP checks.
                if re.fullmatch(r"[0-9.xXa-fA-F]+", host):
                    raise ValueError()
        path = url.path.rstrip("/")
        if any(part in {".", ".."} for part in path.split("/")) or "//" in path:
            raise ValueError()
        for suffix in ("/chat/completions", "/responses", "/messages", "/models"):
            if path.endswith(suffix):
                path = path[:-len(suffix)]
                break
        if not path:
            path = "/v1"
        if not re.fullmatch(r"/[A-Za-z0-9_./-]+", path):
            raise ValueError()
        authority = f"[{host}]" if ":" in host else host.lower()
        if port and port != (443 if url.scheme == "https" else 80):
            authority += f":{port}"
        return urlunsplit((url.scheme, authority, path, "", ""))
    except (ValueError, TypeError):
        raise ValueError("invalid_base_url") from None


def destination_guard(base_url):
    url = urlsplit(base_url)
    if url.hostname in {"localhost", "127.0.0.1", "::1"}:
        return "::1" if url.hostname == "::1" else "127.0.0.1"
    try:
        addresses = socket.getaddrinfo(url.hostname, url.port or 443, type=socket.SOCK_STREAM)
        if not addresses or any(not ipaddress.ip_address(item[4][0]).is_global for item in addresses):
            raise AdapterError("unsafe_destination")
        return addresses[0][4][0]
    except (OSError, ValueError):
        raise AdapterError("network_error") from None


def pinned_destination(base_url, guard):
    """Resolve once; HTTPX connects to that IP, with original Host and TLS name.

    Injected test guards may return None, preserving MockTransport URL assertions.
    Production always uses destination_guard, including numeric loopback pinning.
    """
    address = guard(base_url)
    if address is None:
        return base_url, {}, {}
    url = httpx.URL(base_url)
    return str(url.copy_with(host=address)), {"Host": url.netloc.decode("ascii")}, {"sni_hostname": url.host}


def origin(base_url):
    url = urlsplit(base_url)
    return urlunsplit((url.scheme, url.netloc, "", "", ""))


def credential_scope(base_url):
    # Collision-free origin namespace, not a secret or a cryptographic primitive.
    return base64.urlsafe_b64encode(origin(base_url).encode("ascii")).decode("ascii").rstrip("=")


def _check(response):
    if response.status_code != 200:
        raise AdapterError({401: "invalid_key", 403: "access_denied", 404: "endpoint_or_model_unavailable",
                            402: "quota_exceeded", 429: "rate_limited"}.get(response.status_code, "redirect_denied" if 300 <= response.status_code < 400 else "provider_error"))


def _json(response):
    body = bytearray()
    deadline = time.monotonic() + 90
    for chunk in response.iter_bytes():
        if time.monotonic() > deadline:
            raise AdapterError("timeout")
        body.extend(chunk)
        if len(body) > LIMIT:
            raise AdapterError("response_too_large")
    try:
        data = json.loads(body)
        if not isinstance(data, dict):
            raise ValueError()
        return data
    except (ValueError, UnicodeError):
        raise AdapterError("invalid_response") from None


def _events(response):
    total, data = 0, []
    deadline = time.monotonic() + 90
    for line in response.iter_lines():
        if time.monotonic() > deadline:
            raise AdapterError("timeout")
        total += len(line.encode("utf-8")) + 1
        if total > LIMIT:
            raise AdapterError("response_too_large")
        if not line:
            if data:
                yield "\n".join(data)
                data = []
        elif line.startswith("data:"):
            data.append(line[5:].lstrip(" "))
    if data:
        yield "\n".join(data)


def parse_result(protocol, data):
    text, tools = [], []
    try:
        if protocol == "chat_completions":
            choice = data["choices"][0]
            if choice.get("finish_reason") not in ("stop", "tool_calls"):
                raise ValueError()
            message = choice["message"]
            if isinstance(message.get("content"), str):
                text.append(message["content"])
            for call in message.get("tool_calls", []):
                tools.append({"name": call["function"]["name"], "arguments": json.loads(call["function"]["arguments"])})
        elif protocol == "responses":
            if data.get("status") != "completed":
                raise ValueError()
            for item in data.get("output", []):
                if item.get("type") == "message":
                    text.extend(part["text"] for part in item.get("content", []) if part.get("type") == "output_text")
                elif item.get("type") == "function_call":
                    tools.append({"name": item["name"], "arguments": json.loads(item["arguments"])})
        else:
            if data.get("stop_reason") not in {"end_turn", "tool_use", "stop_sequence"}:
                raise ValueError()
            for item in data["content"]:
                if item.get("type") == "text":
                    text.append(item["text"])
                elif item.get("type") == "tool_use":
                    tools.append({"name": item["name"], "arguments": item["input"]})
        result = "".join(text)
        if len(result) > 32000 or not all(isinstance(t["arguments"], dict) for t in tools):
            raise ValueError()
        if not result.strip() and not tools:
            raise ValueError()
        return {"text": result, "tools": tools}
    except (KeyError, IndexError, TypeError, ValueError, AttributeError):
        raise AdapterError("invalid_response") from None


def parse_stream(protocol, response, report=None):
    pieces, done, stopped = [], False, False
    text_length = 0
    def append(text):
        nonlocal text_length
        if not isinstance(text, str):
            raise ValueError()
        text_length += len(text)
        if text_length > 32000:
            raise ValueError()
        pieces.append(text)
    try:
        for raw in _events(response):
            if done:
                raise ValueError()
            if raw == "[DONE]":
                if protocol != "chat_completions":
                    raise ValueError()
                done = True
                break
            data = json.loads(raw)
            if not isinstance(data, dict):
                raise ValueError()
            if report is not None:
                if protocol == "anthropic":
                    if data.get("type") == "message_start":
                        initial = data.get("message", {}).get("usage")
                        if isinstance(initial, dict):
                            # The initial output count does not confirm the final
                            # output of an interrupted stream.
                            report({"usage": {k: v for k, v in initial.items() if k != "output_tokens"}})
                    else:
                        report(data)
                elif protocol == "responses" and data.get("type") in {"response.completed", "response.failed", "response.incomplete"}:
                    report(data.get("response"))
                elif protocol == "chat_completions" and "usage" in data:
                    report(data)
            if data.get("error") or data.get("type") in {"error", "response.failed", "response.incomplete"}:
                raise ValueError()
            if protocol == "chat_completions":
                for choice in data.get("choices", []):
                    if choice.get("index", 0) != 0:
                        continue
                    if choice.get("finish_reason") not in (None, "stop"):
                        raise ValueError()
                    if choice.get("finish_reason") == "stop":
                        stopped = True
                    text = choice.get("delta", {}).get("content")
                    if choice.get("delta", {}).get("tool_calls") or choice.get("delta", {}).get("function_call"):
                        raise ValueError()
                    if text is not None:
                        if not isinstance(text, str):
                            raise ValueError()
                        append(text)
            elif protocol == "responses":
                if data.get("type") == "response.output_text.delta":
                    append(data["delta"])
                elif data.get("type") == "response.completed":
                    final = parse_result(protocol, data["response"])
                    if final["text"] != "".join(pieces) or final["tools"]:
                        raise ValueError()
                    done = True
            else:
                if data.get("type") == "content_block_start" and data.get("content_block", {}).get("type") == "tool_use" or data.get("delta", {}).get("type") == "input_json_delta":
                    raise ValueError()
                if data.get("type") == "content_block_delta" and data.get("delta", {}).get("type") == "text_delta":
                    append(data["delta"]["text"])
                elif data.get("type") == "message_delta":
                    if data.get("delta", {}).get("stop_reason") not in {"end_turn", "stop_sequence"}:
                        raise ValueError()
                    stopped = True
                elif data.get("type") == "message_stop":
                    done = True
        result = "".join(pieces)
        if not done or not result.strip() or protocol in {"chat_completions", "anthropic"} and not stopped:
            raise ValueError()
        return {"text": result, "tools": []}
    except (KeyError, TypeError, ValueError, AttributeError):
        raise AdapterError("invalid_stream") from None


def build_payload(protocol, model, messages, *, stream=False, probe=None):
    messages = [dict(message) for message in messages]
    system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
    body = {"model": model, "stream": stream}
    if protocol == "chat_completions":
        body.update(messages=messages, max_tokens=1024)
        if stream:
            body["stream_options"] = {"include_usage": True}
    elif protocol == "responses":
        body.update(input=[m for m in messages if m["role"] != "system"], instructions=system, max_output_tokens=1024, store=False)
    else:
        body.update(system=system, messages=[m for m in messages if m["role"] != "system"], max_tokens=1024)
    if probe == "tools":
        schema = {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"], "additionalProperties": False}
        tool = {"name": "nero_capability_probe", "description": "Return ok=true; never executed", "parameters": schema}
        if protocol == "chat_completions":
            body.update(tools=[{"type": "function", "function": tool}], tool_choice={"type": "function", "function": {"name": tool["name"]}})
        elif protocol == "responses":
            body.update(tools=[{"type": "function", **tool}], tool_choice={"type": "function", "name": tool["name"]})
        else:
            body.update(tools=[{"name": tool["name"], "description": tool["description"], "input_schema": schema}], tool_choice={"type": "tool", "name": tool["name"]})
    if probe == "vision":
        # Public, synthetic 1px image; no user's files are opened.
        image = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
        if protocol == "chat_completions":
            body["messages"][-1] = {"role": "user", "content": [{"type": "text", "text": "Describe this image briefly."}, {"type": "image_url", "image_url": {"url": "data:image/png;base64," + image}}]}
        elif protocol == "responses":
            body["input"][-1] = {"role": "user", "content": [{"type": "input_text", "text": "Describe this image briefly."}, {"type": "input_image", "image_url": "data:image/png;base64," + image}]}
        else:
            body["messages"][-1] = {"role": "user", "content": [{"type": "text", "text": "Describe this image briefly."}, {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": image}}]}
    return body


class Adapter:
    def __init__(self, protocol, base_url, *, client_factory=None, guard=destination_guard):
        if protocol not in PROTOCOLS:
            raise ValueError("invalid_protocol")
        self.protocol, self.base_url = protocol, normalize_base_url(base_url)
        self.client_factory = client_factory or (lambda: httpx.Client(timeout=httpx.Timeout(90, connect=10), follow_redirects=False, trust_env=False))
        self.guard = guard

    def request(self, key, *, model=None, messages=None, stream=False, probe=None):
        destination, host_headers, extensions = pinned_destination(self.base_url, self.guard)
        headers = {"Accept": "application/json", **host_headers}
        if key:
            headers.update({"x-api-key": key, "anthropic-version": "2023-06-01"} if self.protocol == "anthropic" else {"Authorization": f"Bearer {key}"})
        try:
            with self.client_factory() as client:
                method = "GET" if messages is None else "POST"
                path = "/models" if messages is None else ENDPOINTS[self.protocol]
                kwargs = {} if messages is None else {"json": build_payload(self.protocol, model, messages, stream=stream, probe=probe)}
                from contextlib import nullcontext
                from nero_backend.usage import received
                observation = received(self.protocol, messages, estimate=not probe) if messages is not None else nullcontext()
                with observation as report:
                    with client.stream(method, destination + path, headers=headers, extensions=extensions, follow_redirects=False, **kwargs) as response:
                        if messages is not None:
                            if response.status_code != 200:
                                try:
                                    report(_json(response))
                                except AdapterError:
                                    pass
                                _check(response)
                            if stream:
                                result = parse_stream(self.protocol, response, report)
                            else:
                                data = _json(response)
                                report(data)
                                result = parse_result(self.protocol, data)
                            report(text=result["text"] if not result["tools"] else None, complete=True)
                            if key and key in json.dumps(result, ensure_ascii=False):
                                raise AdapterError("invalid_response")
                            return result
                        _check(response)
                        items = _json(response).get("data")
                        if not isinstance(items, list):
                            raise AdapterError("catalog_unavailable")
                        result = {"models": sorted({item["id"] for item in items[:2000] if isinstance(item, dict) and isinstance(item.get("id"), str) and 0 < len(item["id"]) <= 200 and item["id"] == item["id"].strip() and not any(ord(c) < 32 or ord(c) == 127 for c in item["id"]) and not looks_like_secret(item["id"])})}
                        if key and key in json.dumps(result, ensure_ascii=False):
                            raise AdapterError("invalid_response")
                        return result
        except httpx.TimeoutException:
            raise AdapterError("timeout") from None
        except (httpx.HTTPError, UnicodeError):
            raise AdapterError("network_error") from None

"""All tests run without outgoing connections or DNS, including startup probes."""

import socket
import sys
from pathlib import Path
import uuid

import pytest


@pytest.fixture(autouse=True)
def no_outbound_network(monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(Path.cwd() / ".test-localappdata"))
    original_connect = socket.socket.connect

    def guarded_connect(sock, address):
        # Windows asyncio uses Python's loopback socketpair implementation for
        # its wake-up pipe. Permit that exact stdlib call site, not arbitrary
        # loopback connections initiated by application code.
        fallback = getattr(socket, "_fallback_socketpair", None)
        caller = sys._getframe(1)
        if fallback is not None and caller.f_code is fallback.__code__:
            return original_connect(sock, address)
        return blocked()

    def blocked(*_args, **_kwargs):
        raise AssertionError("Network access is forbidden in backend tests")

    monkeypatch.setattr(socket.socket, "connect", guarded_connect)
    monkeypatch.setattr(socket.socket, "connect_ex", blocked)
    monkeypatch.setattr(socket, "create_connection", blocked)
    monkeypatch.setattr(socket, "getaddrinfo", blocked)


@pytest.fixture
def db_path():
    path = Path.cwd() / ".test-localappdata" / f"test-{uuid.uuid4().hex}.sqlite3"
    yield path

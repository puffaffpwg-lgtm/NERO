"""Private child-process entry point. Stdout is a one-line bootstrap protocol."""

import asyncio
import json
import secrets
import socket
import sys
import threading

import uvicorn

from nero_backend.app import create_app
from nero_backend.config import Settings


def main() -> int:
    if sys.version_info[:2] != (3, 12):
        return 2
    token = secrets.token_hex(32)
    relay_token = secrets.token_hex(32)
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    sock.listen(128)
    app = create_app(Settings(), session_token=token, relay_token=relay_token)
    server = uvicorn.Server(uvicorn.Config(
        app, log_level="warning", access_log=False, server_header=False,
        proxy_headers=False, timeout_graceful_shutdown=3,
    ))

    def parent_channel():
        # Parent exit closes stdin too. No arbitrary command execution.
        sys.stdin.buffer.readline()
        server.should_exit = True

    threading.Thread(target=parent_channel, daemon=True).start()

    async def serve():
        task = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            while not server.started:
                if task.done():
                    await task
                    return
                await asyncio.sleep(0.02)
            print(json.dumps({"port": sock.getsockname()[1], "token": token, "relay_token": relay_token}), flush=True)
            await task
        finally:
            server.should_exit = True
            await task

    try:
        asyncio.run(serve())
    finally:
        sock.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

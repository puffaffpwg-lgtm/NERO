"""Supported standalone entry point: python -m nero_backend."""

import sys

from pydantic import ValidationError
import uvicorn

from nero_backend.app import create_app
from nero_backend.config import load_settings


def main() -> int:
    if sys.version_info[:2] != (3, 12):
        print("NERO backend requires Python 3.12.", file=sys.stderr)
        return 2
    try:
        settings = load_settings()
    except ValidationError:
        # Pydantic error strings can contain raw input; do not print them.
        print("Invalid backend configuration. Check NERO_BACKEND_* settings.", file=sys.stderr)
        return 2

    uvicorn.run(
        create_app(settings),
        host=settings.host,
        port=settings.port,
        log_level=settings.log_level,
        access_log=False,
        server_header=False,
        proxy_headers=False,
        timeout_graceful_shutdown=5,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

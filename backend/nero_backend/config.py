"""Validated, non-secret process configuration; no files or network required."""

import os
from collections.abc import Mapping
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    # Intentionally not configurable to a public interface in this foundation.
    host: Literal["127.0.0.1"] = "127.0.0.1"
    port: int = Field(default=8765, ge=1, le=65535)
    log_level: Literal["info", "warning", "error", "critical"] = "info"


def load_settings(environ: Mapping[str, str] | None = None) -> Settings:
    source = os.environ if environ is None else environ
    prefix = "NERO_BACKEND_"
    values = {
        key.removeprefix(prefix).lower(): value
        for key, value in source.items()
        if key.startswith(prefix)
    }
    # Unknown prefixed names fail rather than silently ignoring a typo.
    return Settings.model_validate(values)

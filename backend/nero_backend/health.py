"""Public probe contracts; never include paths, settings or exception details."""

from typing import Literal

from pydantic import BaseModel


class HealthResponse(BaseModel):
    service: Literal["nero-backend"] = "nero-backend"
    status: Literal["ok"] = "ok"


class ReadinessResponse(BaseModel):
    service: Literal["nero-backend"] = "nero-backend"
    status: Literal["ready", "not_ready"]


class ErrorResponse(BaseModel):
    error: Literal["internal_error"] = "internal_error"

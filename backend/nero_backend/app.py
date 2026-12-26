"""Application factory: no server, filesystem access or external calls on import."""

from contextlib import asynccontextmanager
import secrets

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from nero_backend.api import desktop_router, router
from nero_backend.config import Settings, load_settings
from nero_backend.core import LifecycleState
from nero_backend.health import ErrorResponse
from nero_backend.identity import OwnerLinkFlow
from nero_backend.storage import MessageStore


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Future required initialization belongs before this flag, never in /health.
    if app.state.store is not None:
        app.state.store.initialize()
        app.state.ai_registry.initialize()
    app.state.lifecycle.initialized = True
    try:
        yield
    finally:
        if app.state.store is not None:
            app.state.ai_registry.memory_jobs.close()
            app.state.model_installer.close()
        app.state.lifecycle.initialized = False


def create_app(settings: Settings | None = None, *, session_token: str | None = None, relay_token: str | None = None, database_path=None) -> FastAPI:
    if session_token is not None and len(session_token) < 64:
        raise ValueError("Invalid desktop session token")
    validated = settings if settings is not None else load_settings()
    app = FastAPI(
        title="NERO Backend",
        version="0.2.0-alpha.1",
        debug=False,
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        redirect_slashes=False,
    )
    app.state.settings = validated
    app.state.lifecycle = LifecycleState()
    app.state.store = MessageStore(database_path) if session_token is not None else None
    app.state.owner_link = OwnerLinkFlow()
    from nero_backend.recent_context import RecentContext
    app.state.recent_context = RecentContext()
    app.state.discord_history_epochs = {}
    if session_token is not None:
        from nero_backend.ai_registry import Registry, router as ai_router
        from nero_backend.model_setup import ModelInstaller, router as model_router
        app.state.model_installer = ModelInstaller()
        app.include_router(model_router)
        from nero_backend.ai_speech import SpeechAdapter, router as ai_speech_router
        app.state.ai_registry = Registry(app.state.store.path)
        app.state.ai_registry.tts_factory = SpeechAdapter
        app.include_router(ai_router)
        from nero_backend.usage import router as usage_router
        app.include_router(usage_router)
        app.include_router(ai_speech_router)
        from nero_backend.actions import ActionDispatcher, router as actions_router
        app.state.actions = ActionDispatcher()
        app.include_router(actions_router)
        from nero_backend.provider import router as provider_router
        from nero_backend.elevenlabs import router as elevenlabs_router
        from nero_backend.resellapi import router as resellapi_router
        app.include_router(provider_router)
        app.include_router(elevenlabs_router)
        app.include_router(resellapi_router)
        app.include_router(desktop_router)
        @app.middleware("http")
        async def desktop_boundary(request: Request, call_next):
            # Native Rust requests have no browser Origin. Deny ALL browser origins,
            # including null and the Tauri origin: the WebView must use narrow IPC.
            if "origin" in request.headers:
                return JSONResponse(status_code=403, content={"error": "forbidden_origin"})
            authorization = request.headers.get("authorization", "")
            desktop_auth = secrets.compare_digest(authorization.encode("utf-8"), f"Bearer {session_token}".encode("ascii"))
            relay_auth = relay_token is not None and secrets.compare_digest(authorization.encode("utf-8"), f"Bearer {relay_token}".encode("ascii"))
            if not desktop_auth and not relay_auth:
                return JSONResponse(status_code=401, content={"error": "unauthorized"})
            path = request.url.path
            relay_only = {"/internal/discord/link/claim", "/internal/discord/memory/consent", "/internal/discord/memory/automatic", "/internal/discord/message"}
            relay_only.update({"/internal/discord/memory/server", "/internal/discord/memory/episodes", "/internal/discord/history"})
            if relay_auth and path not in {"/internal/discord/status", "/internal/discord/message", "/internal/discord/speech", *relay_only}:
                if path.startswith("/internal/actions"):
                    app.state.actions.record("request", "source_denied", "discord")
                return JSONResponse(status_code=403, content={"error": "relay_scope_denied"})
            if path in relay_only and not relay_auth:
                return JSONResponse(status_code=403, content={"error": "relay_required"})
            request.state.action_actor = "desktop_owner" if desktop_auth else "discord"
            from nero_backend.voice_usage import scope
            if path in {"/internal/ai/speech", "/internal/discord/speech", "/internal/elevenlabs/speech", "/internal/resellapi/speech"}:
                legacy = "elevenlabs" if path == "/internal/elevenlabs/speech" else "resellapi" if path == "/internal/resellapi/speech" else None
                if path == "/internal/discord/speech":
                    try:
                        body = await request.json()
                    except ValueError:
                        body = None
                    legacy = body.get("provider") if isinstance(body, dict) else None
                with app.state.ai_registry.connect() as db:
                    row = db.execute("SELECT id FROM ai_providers WHERE legacy=?", (legacy,)).fetchone() if legacy in {"elevenlabs", "resellapi"} else None
                with scope(app.state.ai_registry.voice_usage, row[0] if row else None, "discord_voice" if path == "/internal/discord/speech" else "desktop"):
                    return await call_next(request)
            return await call_next(request)

    app.include_router(router)

    from fastapi.exceptions import RequestValidationError
    from fastapi.exception_handlers import request_validation_exception_handler

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        if request.url.path.startswith("/internal/ai"):
            return JSONResponse({"status": "invalid_request"}, status_code=422, headers={"Cache-Control": "no-store"})
        return await request_validation_exception_handler(request, exc)

    @app.exception_handler(Exception)
    async def internal_error(_request: Request, _exc: Exception) -> JSONResponse:
        return JSONResponse(
            status_code=500,
            content=ErrorResponse().model_dump(),
            headers={"Cache-Control": "no-store"},
        )

    return app

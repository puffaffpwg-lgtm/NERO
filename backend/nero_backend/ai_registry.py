"""One provider/credential identity; independent task routes in the existing SQLite."""
from datetime import datetime, timezone
import json
import re
import sqlite3
import time
import uuid
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from typing import Literal

from nero_backend.ai_adapters import Adapter, AdapterError, normalize_base_url, origin, credential_scope, looks_like_secret

router = APIRouter(prefix="/internal/ai")
TASKS = {"dialogue", "simple_dialogue", "memory", "speech", "image_generation", "image_edit", "vision"}
FUTURE = {"image_generation", "image_edit", "vision"}
ID = re.compile(r"p_[a-f0-9]{32}")


def now():
    return datetime.now(timezone.utc).isoformat()


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class ProviderDraft(Strict):
    name: str = Field(min_length=1, max_length=80)
    base_url: str = Field(min_length=1, max_length=500)
    chat_protocol: Literal["chat_completions", "responses", "anthropic"] | None = None
    tts_protocol: Literal["resellapi_jobs", "elevenlabs_tts", "openai_speech"] | None = None
    model_id: str = Field(default="", max_length=200)
    voice_id: str = Field(default="", max_length=200)
    streaming: bool = False

    @field_validator("base_url")
    @classmethod
    def safe_url(cls, value):
        return normalize_base_url(value)

    @field_validator("name", "model_id", "voice_id")
    @classmethod
    def clean_string(cls, value):
        if value != value.strip() or any(ord(c) < 32 or ord(c) == 127 for c in value) or looks_like_secret(value):
            raise ValueError("invalid_text")
        return value


class ManageAction(Strict):
    op: Literal["create", "update", "delete", "migrate", "catalog", "cached_catalog", "probe", "assign", "key_bound", "key_unbound", "revoke_network"]
    provider_id: str | None = Field(default=None, max_length=50)
    revision: int | None = Field(default=None, ge=1)
    profile: ProviderDraft | None = None
    task: Literal["dialogue", "simple_dialogue", "memory", "speech", "image_generation", "image_edit", "vision"] | None = None
    model_id: str = Field(default="", max_length=200)
    voice_id: str = Field(default="", max_length=200)
    context_tokens: int | None = Field(default=None, ge=1025, le=10_000_000)
    capability: Literal["chat", "streaming", "tools", "vision", "tts"] = "chat"
    confirmed: bool = False
    legacy: dict[str, str] | None = None

    @field_validator("model_id", "voice_id")
    @classmethod
    def safe_identifier(cls, value):
        return ProviderDraft.clean_string(value)

    @model_validator(mode="after")
    def required_arguments(self):
        if self.op not in {"create", "migrate", "assign"} and (not self.provider_id or self.revision is None):
            raise ValueError("provider_and_revision_required")
        if self.op == "create" and self.profile is None:
            raise ValueError("profile_required")
        if self.op == "assign" and (self.task is None or self.provider_id is not None and self.revision is None):
            raise ValueError("task_and_revision_required")
        return self


class Registry:
    def __init__(self, path):
        from nero_backend.memory_jobs import MemoryJobs
        self.path = path
        from nero_backend.usage import Usage
        self.usage = Usage(self)
        from nero_backend.voice_usage import VoiceUsage
        self.voice_usage = VoiceUsage(self)
        self.memory_jobs = MemoryJobs()
        self.adapter_factory = Adapter
        self.tts_factory = None  # Installed by the speech adapter module.

    def connect(self):
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        return db

    def initialize(self):
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS ai_providers (id TEXT PRIMARY KEY, config TEXT NOT NULL, revision INTEGER NOT NULL,
                    key_origin TEXT, network_revision INTEGER, legacy TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS ai_task_routes (task TEXT PRIMARY KEY, provider_id TEXT, model_id TEXT NOT NULL DEFAULT '',
                    voice_id TEXT NOT NULL DEFAULT '', consent_revision INTEGER, enabled INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS ai_model_checks (provider_id TEXT NOT NULL, model_id TEXT NOT NULL,
                    capability TEXT NOT NULL, revision INTEGER NOT NULL, status TEXT NOT NULL, latency_ms REAL, checked_at TEXT NOT NULL,
                    PRIMARY KEY(provider_id,model_id,capability));
                CREATE TABLE IF NOT EXISTS ai_model_catalogs (provider_id TEXT PRIMARY KEY, revision INTEGER NOT NULL,
                    models TEXT NOT NULL, updated_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS ai_registry_meta (name TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS ai_credential_scopes (provider_id TEXT NOT NULL, scope TEXT NOT NULL,
                    PRIMARY KEY(provider_id,scope));
            """)
            if "route_version" not in {row[1] for row in db.execute("PRAGMA table_info(ai_task_routes)")}:
                db.execute("ALTER TABLE ai_task_routes ADD COLUMN route_version TEXT")

            if "context_tokens" not in {row[1] for row in db.execute("PRAGMA table_info(ai_task_routes)")}:
                db.execute("ALTER TABLE ai_task_routes ADD COLUMN context_tokens INTEGER")

        self.usage.initialize()
        self.voice_usage.initialize()

    @staticmethod
    def public(row):
        data = json.loads(row["config"])
        return {**data, "id": row["id"], "revision": row["revision"], "legacy": row["legacy"],
                "credential_scope": credential_scope(data["base_url"]),
                "credential_bound": bool(row["key_origin"]), "network_allowed": row["network_revision"] == row["revision"],
                "created_at": row["created_at"], "updated_at": row["updated_at"]}

    def get(self, provider_id, revision=None):
        with self.connect() as db:
            row = db.execute("SELECT * FROM ai_providers WHERE id=?", (provider_id,)).fetchone()
        if row is None:
            raise AdapterError("provider_missing")
        if revision is not None and revision != row["revision"]:
            raise AdapterError("configuration_changed")
        return row

    def snapshot(self):
        with self.connect() as db:
            return {"providers": [self.public(row) for row in db.execute("SELECT * FROM ai_providers ORDER BY created_at,id")],
                    "routes": [dict(row) for row in db.execute("SELECT * FROM ai_task_routes ORDER BY task")],
                    "checks": [dict(row) for row in db.execute("SELECT * FROM ai_model_checks")],
                    "catalogs": [{"provider_id": row["provider_id"], "revision": row["revision"], "count": len(json.loads(row["models"])), "updated_at": row["updated_at"]}
                                 for row in db.execute("SELECT * FROM ai_model_catalogs")],
                    "future_tasks": sorted(FUTURE)}

    def create(self, draft):
        if draft.chat_protocol is None and draft.tts_protocol is None:
            raise AdapterError("protocol_required")
        provider_id = "p_" + uuid.uuid4().hex
        with self.connect() as db:
            if db.execute("SELECT COUNT(*) FROM ai_providers").fetchone()[0] >= 32:
                raise AdapterError("provider_limit")
            db.execute("INSERT INTO ai_providers(id,config,revision,created_at,updated_at) VALUES(?,?,1,?,?)",
                       (provider_id, draft.model_dump_json(), now(), now()))
        return provider_id

    def update(self, action):
        if action.profile is None or action.revision is None:
            raise AdapterError("invalid_request")
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM ai_providers WHERE id=?", (action.provider_id,)).fetchone()
            if row is None or row["legacy"]:
                raise AdapterError("legacy_configuration_managed_separately")
            if row["revision"] != action.revision:
                raise AdapterError("configuration_changed")
            assigned = db.execute("SELECT task FROM ai_task_routes WHERE provider_id=? AND enabled=1", (row["id"],)).fetchall()
            if assigned and not action.confirmed:
                raise AdapterError("assigned_provider_confirmation_required")
            if not action.profile.chat_protocol and not action.profile.tts_protocol:
                raise AdapterError("protocol_required")
            before, after = json.loads(row["config"]), action.profile.model_dump()
            changed = any(before.get(k) != after.get(k) for k in ("base_url", "chat_protocol", "tts_protocol"))
            revision = row["revision"] + 1
            same_origin = origin(before["base_url"]) == origin(after["base_url"])
            db.execute("UPDATE ai_providers SET config=?,revision=?,key_origin=?,network_revision=?,updated_at=? WHERE id=?",
                       (json.dumps(after), revision, row["key_origin"] if same_origin else None,
                        revision if not changed and row["network_revision"] == row["revision"] else None, now(), row["id"]))
            if changed:
                db.execute("DELETE FROM ai_model_checks WHERE provider_id=?", (row["id"],))
                db.execute("DELETE FROM ai_model_catalogs WHERE provider_id=?", (row["id"],))
                db.execute("UPDATE ai_task_routes SET consent_revision=NULL WHERE provider_id=?", (row["id"],))
            else:
                db.execute("UPDATE ai_task_routes SET consent_revision=? WHERE provider_id=? AND consent_revision=? AND task!='simple_dialogue'", (revision, row["id"], row["revision"]))
                db.execute("UPDATE ai_model_checks SET revision=? WHERE provider_id=?", (revision, row["id"]))
                db.execute("UPDATE ai_model_catalogs SET revision=? WHERE provider_id=?", (revision, row["id"]))

    def delete(self, action):
        if not action.confirmed:
            raise AdapterError("delete_confirmation_required")
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM ai_providers WHERE id=?", (action.provider_id,)).fetchone()
            if row is None:
                raise AdapterError("provider_missing")
            if row["revision"] != action.revision:
                raise AdapterError("configuration_changed")
            # Keep explicit disabled routes. Never silently resurrect a legacy route.
            db.execute("UPDATE ai_task_routes SET provider_id=NULL,enabled=0,consent_revision=NULL WHERE provider_id=?", (action.provider_id,))
            for table in ("ai_model_checks", "ai_model_catalogs"):
                db.execute(f"DELETE FROM {table} WHERE provider_id=?", (action.provider_id,))
            db.execute("DELETE FROM ai_providers WHERE id=?", (action.provider_id,))
            scopes = [item[0] for item in db.execute("SELECT scope FROM ai_credential_scopes WHERE provider_id=?", (action.provider_id,))]
            scopes.append(credential_scope(json.loads(row["config"])["base_url"]))
            db.execute("DELETE FROM ai_credential_scopes WHERE provider_id=?", (action.provider_id,))
        return sorted(set(scopes))

    def bind_key(self, provider_id, revision):
        row = self.get(provider_id, revision)
        if row["legacy"] or not ID.fullmatch(provider_id):
            raise AdapterError("invalid_provider")
        with self.connect() as db:
            changed = db.execute("UPDATE ai_providers SET key_origin=? WHERE id=? AND revision=?",
                                 (origin(json.loads(row["config"])["base_url"]), provider_id, revision)).rowcount
            if not changed:
                raise AdapterError("configuration_changed")
            db.execute("INSERT OR IGNORE INTO ai_credential_scopes VALUES(?,?)", (provider_id, credential_scope(json.loads(row["config"])["base_url"])))

    @staticmethod
    def is_cloud(config):
        return urlsplit(config["base_url"]).hostname not in {"localhost", "127.0.0.1", "::1"}

    def key(self, row):
        from nero_backend.provider import read_key
        config = json.loads(row["config"])
        if row["legacy"]:
            if row["legacy"] in {"ollama", "qwen"}:
                return ""
            try:
                return read_key(row["legacy"])
            except (RuntimeError, OSError, AttributeError, UnicodeError):
                raise AdapterError("key_unavailable") from None
        if not row["key_origin"]:
            if not self.is_cloud(config):
                return ""
            raise AdapterError("key_unavailable")
        if row["key_origin"] != origin(config["base_url"]):
            raise AdapterError("credential_host_mismatch")
        try:
            return read_key(row["id"] + "." + credential_scope(config["base_url"]))
        except (RuntimeError, OSError, AttributeError, UnicodeError):
            raise AdapterError("key_unavailable") from None

    def network(self, row, confirmed=False):
        if row["network_revision"] == row["revision"]:
            return
        if not confirmed:
            raise AdapterError("network_consent_required")
        with self.connect() as db:
            db.execute("UPDATE ai_providers SET network_revision=revision WHERE id=? AND revision=?", (row["id"], row["revision"]))

    def catalog(self, action):
        row = self.get(action.provider_id, action.revision)
        config = json.loads(row["config"])
        if not config.get("chat_protocol") or row["legacy"]:
            raise AdapterError("catalog_unsupported")
        self.network(row, action.confirmed)
        started = time.perf_counter()
        result = self.adapter_factory(config["chat_protocol"], config["base_url"]).request(self.key(row))
        latency = round((time.perf_counter() - started) * 1000, 2)
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            current = db.execute("SELECT revision FROM ai_providers WHERE id=?", (row["id"],)).fetchone()
            if current is None or current["revision"] != row["revision"]:
                raise AdapterError("configuration_changed")
            db.execute("INSERT OR REPLACE INTO ai_model_catalogs VALUES(?,?,?,?)", (row["id"], row["revision"], json.dumps(result["models"]), now()))
        return {"models": result["models"], "latency_ms": latency}

    def probe(self, action):
        row = self.get(action.provider_id, action.revision)
        config = json.loads(row["config"])
        with self.usage.scope(row["id"], action.model_id, "probe", "desktop", not self.is_cloud(config)):
            from nero_backend.voice_usage import scope
            with scope(self.voice_usage, row["id"], task="probe"):
                return self._probe(action)

    def _probe(self, action):
        row = self.get(action.provider_id, action.revision)
        config = json.loads(row["config"])
        if not action.confirmed:
            raise AdapterError("probe_confirmation_required")
        self.network(row, True)
        if row["legacy"]:
            raise AdapterError("legacy_probe_use_existing_controls")
        started = time.perf_counter()
        status = "verified"
        try:
            if action.capability == "tts":
                if self.tts_factory is None or not config.get("tts_protocol"):
                    raise AdapterError("unsupported")
                self.tts_factory(config["tts_protocol"], config["base_url"]).synthesize(self.key(row), "Проверка.", action.model_id, action.voice_id)
            else:
                if not config.get("chat_protocol") or not action.model_id.strip():
                    raise AdapterError("model_required")
                result = self.adapter_factory(config["chat_protocol"], config["base_url"]).request(self.key(row), model=action.model_id,
                    messages=[{"role": "user", "content": "Reply OK. If a probe tool is provided, call it with ok=true."}],
                    stream=action.capability == "streaming", probe=action.capability if action.capability in {"tools", "vision"} else None)
                if action.capability == "tools" and not any(call["name"] == "nero_capability_probe" and call["arguments"] == {"ok": True} for call in result["tools"]):
                    raise AdapterError("capability_not_confirmed")
        except AdapterError as exc:
            status = exc.code
        latency = round((time.perf_counter() - started) * 1000, 2)
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            current = db.execute("SELECT revision FROM ai_providers WHERE id=?", (row["id"],)).fetchone()
            if current is None or current["revision"] != row["revision"]:
                raise AdapterError("configuration_changed")
            db.execute("INSERT OR REPLACE INTO ai_model_checks VALUES(?,?,?,?,?,?,?)", (row["id"], action.model_id, action.capability, row["revision"], status, latency, now()))
        return {"capability": action.capability, "status": status, "latency_ms": latency}

    def assign(self, action):
        if action.task not in TASKS:
            raise AdapterError("invalid_task")
        if not action.confirmed:
            raise AdapterError("route_confirmation_required")
        if action.provider_id is None:
            with self.connect() as db:
                db.execute("INSERT OR REPLACE INTO ai_task_routes(task,enabled) VALUES(?,0)", (action.task,))
            return
        if action.task in FUTURE:
            raise AdapterError("unsupported")
        row = self.get(action.provider_id, action.revision)
        config = json.loads(row["config"])
        if action.task == "simple_dialogue":
            self.resolve("dialogue")  # An explicitly disabled primary is not bypassed.
            if not row["legacy"] and self.is_cloud(config) and not row["key_origin"]:
                raise AdapterError("key_unavailable")
        if action.task == "speech":
            if not config.get("tts_protocol") and row["legacy"] not in {"qwen", "elevenlabs", "resellapi"}:
                raise AdapterError("unsupported")
            if row["legacy"] == "qwen" and action.voice_id and action.voice_id not in {"nero", "nero_calm", "nero_playful"}:
                raise AdapterError("invalid_voice")
            if row["legacy"] in {"elevenlabs", "resellapi"}:
                voice_pattern = r"[A-Za-z0-9]{1,80}" if row["legacy"] == "elevenlabs" else r"[A-Za-z0-9_-]{1,80}"
                if not re.fullmatch(voice_pattern, action.voice_id) or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", action.model_id):
                    raise AdapterError("voice_and_model_required")
            if config.get("tts_protocol") == "elevenlabs_tts" and not action.voice_id.strip():
                raise AdapterError("voice_required")
            if config.get("tts_protocol") in {"openai_speech", "resellapi_jobs"} and (not action.model_id.strip() or not action.voice_id.strip()):
                raise AdapterError("voice_and_model_required")
        elif not action.model_id.strip() or (not config.get("chat_protocol") and row["legacy"] not in {"starimg", "ollama"}):
            raise AdapterError("model_required")
        if action.task == "speech" and action.context_tokens is not None:
            raise AdapterError("unsupported")
        with self.connect() as db:
            db.execute("INSERT OR REPLACE INTO ai_task_routes(task,provider_id,model_id,voice_id,consent_revision,enabled,route_version,context_tokens) VALUES(?,?,?,?,?,1,?,?)", (action.task, row["id"], action.model_id, action.voice_id, row["revision"], uuid.uuid4().hex, action.context_tokens))
            db.execute("UPDATE ai_providers SET network_revision=revision WHERE id=? AND revision=?", (row["id"], row["revision"]))

    def resolve(self, task):
        with self.connect() as db:
            route = db.execute("SELECT * FROM ai_task_routes WHERE task=?", (task,)).fetchone()
        if route is None:
            return None  # Only an absent migration route retains the original path.
        if not route["enabled"] or not route["provider_id"]:
            raise AdapterError("route_not_configured")
        row = self.get(route["provider_id"])
        if route["consent_revision"] != row["revision"]:
            raise AdapterError("route_consent_required")
        return row, dict(route)

    def migrate(self, legacy):
        allowed = {"provider", "starimg_model", "ollama_model", "speech_provider", "eleven_voice", "eleven_model", "resell_voice", "resell_model", "qwen_voice"}
        if set(legacy) - allowed or any(len(value) > 200 or any(ord(c) < 32 for c in value) or looks_like_secret(value) for value in legacy.values()):
            raise AdapterError("invalid_migration")
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM ai_registry_meta WHERE name='legacy_import_v1'").fetchone():
                return
            def insert(provider_id, name, source, base, model="", voice=""):
                config = {"name": name, "base_url": base, "chat_protocol": None, "tts_protocol": None,
                          "model_id": model, "voice_id": voice, "streaming": False}
                db.execute("INSERT OR IGNORE INTO ai_providers(id,config,revision,legacy,created_at,updated_at) VALUES(?,?,1,?,?,?)",
                           (provider_id, json.dumps(config), source, now(), now()))
            insert("legacy_ollama", "Ollama · локально", "ollama", "http://127.0.0.1:11434/v1", legacy.get("ollama_model", ""))
            insert("legacy_qwen", "Qwen3-TTS · локально", "qwen", "http://127.0.0.1/v1", voice=legacy.get("qwen_voice", ""))
            if legacy.get("starimg_model"):
                insert("legacy_starimg", "Starimg · существующее подключение", "starimg", "https://ai.starimg.ru/v1", legacy["starimg_model"])
            if legacy.get("eleven_voice") or legacy.get("speech_provider") == "elevenlabs":
                insert("legacy_elevenlabs", "ElevenLabs · существующее подключение", "elevenlabs", "https://api.elevenlabs.io/v1", legacy.get("eleven_model", ""), legacy.get("eleven_voice", ""))
            if legacy.get("resell_voice") or legacy.get("speech_provider") == "resellapi":
                insert("legacy_resellapi", "ResellAPI · существующее подключение", "resellapi", "https://resellapi.top/v1", legacy.get("resell_model", ""), legacy.get("resell_voice", ""))
            # Existing localStorage/credentials remain untouched. Import is not a route switch.
            if not legacy.get("starimg_model") and not legacy.get("ollama_model"):
                db.execute("INSERT OR IGNORE INTO ai_task_routes(task,enabled) VALUES('dialogue',0)")
            if not legacy.get("speech_provider"):
                db.execute("INSERT OR IGNORE INTO ai_task_routes(task,enabled) VALUES('speech',0)")
            db.execute("INSERT INTO ai_registry_meta VALUES('legacy_import_v1','1')")

    def context_window(self, task="dialogue"):
        # Invalid/disabled routes are reported by chat, never replaced.
        try:
            resolved = self.resolve(task)
        except AdapterError:
            return None
        return resolved[1].get("context_tokens") if resolved else None

    def chat(self, payload, task="dialogue", expected_route=None, source="desktop"):
        resolved = self.resolve(task)
        if resolved:
            row, route = resolved
            provider_id, model = row["id"], route["model_id"]
            local = row["legacy"] == "ollama" or not self.is_cloud(json.loads(row["config"]))
        else:
            # Old clients may call before registry import. Attribute without creating a provider.
            provider_id, model, local = None, payload.model_id, payload.provider == "ollama"
        with self.usage.scope(provider_id, model, task, source, local):
            return self._chat(payload, resolved, expected_route)

    def _chat(self, payload, resolved, expected_route=None):
        from nero_backend.provider import chat, prepared_messages
        if resolved is None:
            if expected_route is not None and expected_route != ("legacy", None, None):
                raise AdapterError("configuration_changed")
            return chat(payload)
        row, route = resolved
        if expected_route is not None and (row["id"], row["revision"], route["route_version"]) != expected_route:
            raise AdapterError("configuration_changed")
        from nero_backend.provider import fit_model_budget
        payload = fit_model_budget(payload.model_copy(update={"model_id": route["model_id"]}), route.get("context_tokens"))
        self.network(row)
        config = json.loads(row["config"])
        if row["legacy"] in {"starimg", "ollama"}:
            return chat(payload.model_copy(update={"provider": row["legacy"], "model_id": route["model_id"]}))
        if not config.get("chat_protocol"):
            raise AdapterError("unsupported")
        messages = prepared_messages(payload)
        result = self.adapter_factory(config["chat_protocol"], config["base_url"]).request(self.key(row),
            model=route["model_id"], messages=messages, stream=config.get("streaming", False))
        if result["tools"]:
            raise AdapterError("unexpected_tool_call")
        return {"status": "ok", "text": result["text"]}


def require_owner(request):
    if getattr(request.state, "action_actor", None) != "desktop_owner":
        raise HTTPException(403, "desktop_owner_required")


@router.get("")
def snapshot(request: Request):
    require_owner(request)
    return JSONResponse(request.app.state.ai_registry.snapshot(), headers={"Cache-Control": "no-store"})


@router.post("/action")
def manage(payload: ManageAction, request: Request):
    require_owner(request)
    registry = request.app.state.ai_registry
    try:
        result = {}
        if payload.op == "create":
            if payload.profile is None:
                raise AdapterError("invalid_request")
            result = {"provider_id": registry.create(payload.profile)}
        elif payload.op == "update": registry.update(payload)
        elif payload.op == "delete": result = {"credential_scopes": registry.delete(payload)}
        elif payload.op == "key_bound": registry.bind_key(payload.provider_id, payload.revision)
        elif payload.op == "key_unbound":
            row = registry.get(payload.provider_id, payload.revision)
            with registry.connect() as db:
                db.execute("UPDATE ai_providers SET key_origin=NULL WHERE id=? AND revision=?", (row["id"], row["revision"]))
                result = {"credential_scopes": sorted({credential_scope(json.loads(row["config"])["base_url"]),
                    *[item[0] for item in db.execute("SELECT scope FROM ai_credential_scopes WHERE provider_id=?", (row["id"],))]})}
        elif payload.op == "catalog": result = registry.catalog(payload)
        elif payload.op == "cached_catalog":
            row = registry.get(payload.provider_id, payload.revision)
            with registry.connect() as db:
                cached = db.execute("SELECT models FROM ai_model_catalogs WHERE provider_id=? AND revision=?", (row["id"], row["revision"])).fetchone()
            result = {"models": json.loads(cached["models"]) if cached else []}
        elif payload.op == "probe": result = registry.probe(payload)
        elif payload.op == "assign": registry.assign(payload)
        elif payload.op == "migrate": registry.migrate(payload.legacy or {})
        elif payload.op == "revoke_network":
            row = registry.get(payload.provider_id, payload.revision)
            with registry.connect() as db:
                db.execute("UPDATE ai_providers SET network_revision=NULL WHERE id=?", (row["id"],))
                db.execute("UPDATE ai_task_routes SET consent_revision=NULL WHERE provider_id=?", (row["id"],))
        return JSONResponse({"status": "ok", **result, "state": registry.snapshot()}, headers={"Cache-Control": "no-store"})
    except AdapterError as exc:
        return JSONResponse({"status": exc.code}, headers={"Cache-Control": "no-store"})

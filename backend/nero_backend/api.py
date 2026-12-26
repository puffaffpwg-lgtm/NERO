"""HTTP boundary. Future protected API must be separate from public probes."""

from typing import Literal
import re
from datetime import date

from fastapi import APIRouter, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator
from starlette.concurrency import run_in_threadpool

from nero_backend.health import HealthResponse, ReadinessResponse
from nero_backend.identity import LOCAL_PROFILE, ConversationIdentity, DiscordActor, DiscordId, LinkClaim, LinkConfirmation
from nero_backend.memory import handle_command, personal_discord_fact, safe_fact
from nero_backend.social_memory import PUBLIC_KINDS, matching_notes, memory_summary, note_key, now, scope_for_guild, valid_note


router = APIRouter()
desktop_router = APIRouter()

class HistoryMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=8000)

class HistoryResponse(BaseModel): messages: list[HistoryMessage]

class MemoryItem(BaseModel):
    id: int
    category: Literal["identity", "preference", "behavior", "context"]
    fact_key: str = Field(min_length=1, max_length=80)
    value: str = Field(min_length=1, max_length=1000)
    source: str = Field(default="local", pattern=r"^[a-z0-9_-]{1,40}$")
    subject_id: str = Field(default="local-user", pattern=r"^[A-Za-z0-9_.:@-]{1,120}$")
    status: str
    created_by: str
    origin: str
    capture_method: Literal["manual", "automatic"]
    confidence: float | None = None
    kind: str
    title: str | None = None
    occurred_at: str | None = None
    created_at: str
    updated_at: str
    owner_id: str
    access_scope: str

class MemoryUpsert(BaseModel):
    model_config = ConfigDict(extra="forbid")
    category: Literal["identity", "preference", "behavior", "context"]
    fact_key: str = Field(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9_.:-]+$")
    value: str = Field(min_length=1, max_length=1000)
    source: str = Field(default="local", pattern=r"^[a-z0-9_-]{1,40}$")
    subject_id: str = Field(default="local-user", pattern=r"^[A-Za-z0-9_.:@-]{1,120}$")
    title: str | None = Field(default=None, max_length=72)

class LearningProposal(BaseModel):
    model_config = ConfigDict(extra="forbid")
    category: Literal["identity", "preference", "behavior", "context"]
    fact_key: str = Field(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9_.:-]+$")
    value: str = Field(min_length=1, max_length=1000)
    source: str = Field(default="local", pattern=r"^[a-z0-9_-]{1,40}$")
    subject_id: str = Field(default="local-user", pattern=r"^[A-Za-z0-9_.:@-]{1,120}$")

class VoicePrevious(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user: str = Field(min_length=1, max_length=1200)
    assistant: str = Field(min_length=1, max_length=1200)


class DiscordMessage(DiscordActor):
    server_id: DiscordId | Literal["dm"] | None = None
    channel_id: DiscordId
    source: Literal["discord_text", "discord_voice"] = "discord_text"
    voice_previous: VoicePrevious | None = None
    memory_only: bool = False
    episode_topic: str | None = Field(default=None, min_length=2, max_length=72)
    content: str = Field(min_length=1, max_length=8000)
    model_id: str = Field(min_length=1, max_length=200)
    # Профиль поведения выбирает владелец в desktop-настройках. Бот не может
    # задать его сам: поле приходит из доверенного desktop-контура.
    personality_style: str = Field(default="adaptive", max_length=40)

    @model_validator(mode="after")
    def voice_requires_guild(self):
        if self.source == "discord_voice" and self.server_id in (None, "dm"):
            raise ValueError("Discord voice requires a guild")
        if self.voice_previous is not None and self.source != "discord_voice":
            raise ValueError("Voice context requires Discord voice")
        if self.episode_topic is not None and (self.source != "discord_text" or self.memory_only):
            raise ValueError("Episode continuation requires a private text reply")
        return self

class DiscordResponse(BaseModel):
    status: Literal["ok", "desktop_offline", "provider_error", "invalid_request"]
    text: str | None = None
    subject_id: str | None = None
    account_id: str | None = None
    private_text: str | None = None


class DiscordHistoryOperation(DiscordActor):
    server_id: DiscordId | Literal["dm"] | None = None
    channel_id: DiscordId
    source: Literal["discord_text", "discord_voice"]
    action: Literal["status", "enable", "disable", "clear"] = "status"
    confirm: bool = False
    all_scopes: bool = False

    @model_validator(mode="after")
    def voice_requires_guild(self):
        if self.all_scopes and self.action == "enable":
            raise ValueError("Enable requires an exact scope")
        if self.source == "discord_voice" and self.server_id in (None, "dm"):
            raise ValueError("Discord voice requires a guild")
        return self


class MemoryCommand(BaseModel):
    model_config = ConfigDict(extra="forbid")
    content: str = Field(min_length=1, max_length=8000)


class MemoryPreference(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool


class DiscordConsent(MemoryPreference):
    user_id: DiscordId


class NoteOperation(DiscordActor):
    action: Literal["list", "save", "edit", "delete"]
    title: str | None = Field(default=None, max_length=72)
    summary: str | None = Field(default=None, max_length=250)
    entry_id: int | None = Field(default=None, gt=0)
    channel_id: DiscordId


class ServerNoteOperation(NoteOperation):
    guild_id: DiscordId
    can_manage: bool
    public: bool = False
    kind: Literal["meme", "event", "community"] | None = None
    occurred_on: date | None = None


class EpisodeOperation(NoteOperation):
    guild_id: DiscordId | None = None

class DiscordSpeech(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=600)
    voice_id: str = Field(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9_-]+$")
    model_id: str = Field(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9_-]+$")
    provider: Literal["resellapi", "elevenlabs", "registered", "disabled"] = "resellapi"

@desktop_router.get("/internal/history", response_model=HistoryResponse)
async def history(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    return {"messages": request.app.state.store.recent()}

@desktop_router.post("/internal/history/append", response_model=HistoryResponse)
async def append_history(payload: list[HistoryMessage], request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    request.app.state.store.append([item.model_dump() for item in payload])
    return {"messages": []}

@desktop_router.delete("/internal/history", response_model=HistoryResponse)
async def clear_history(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    request.app.state.store.clear()
    return {"messages": []}

_DISCORD_SCOPE = re.compile(r"discord:(dm|[1-9][0-9]{0,19}):([1-9][0-9]{0,19})")


def _scope(store, subject_id: str, *, write: bool = False) -> tuple[str, str]:
    if subject_id == LOCAL_PROFILE:
        return "local", LOCAL_PROFILE
    discord_scope = _DISCORD_SCOPE.fullmatch(subject_id)
    if discord_scope is None or discord_scope[2] != store.linked_discord_user():
        raise HTTPException(403, "memory_scope_denied")
    if write and not store.discord_memory_consent(discord_scope[2]):
        raise HTTPException(403, "memory_consent_required")
    return "discord", subject_id


def _memory_item(row):
    scope = _DISCORD_SCOPE.fullmatch(row["subject_id"]) if row["source"] == "discord" else None
    return {**row, "owner_id": f"discord:{scope[2]}" if scope else LOCAL_PROFILE,
            "access_scope": ("discord_dm" if scope[1] == "dm" else "discord_guild") if scope else "desktop"}


@desktop_router.get("/internal/memory/scopes")
async def memory_scopes(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    store = request.app.state.store
    result = [{"subject_id": LOCAL_PROFILE, "label": "Локальный профиль Desktop", "writable": True}]
    linked = store.linked_discord_user()
    if linked:
        writable = store.discord_memory_consent(linked)
        for subject in sorted(set(store.discord_memory_scopes(linked)) | {f"discord:dm:{linked}"}):
            match = _DISCORD_SCOPE.fullmatch(subject)
            if match and match[2] == linked:
                result.append({"subject_id": subject, "label": "Личные сообщения Discord" if match[1] == "dm" else f"Discord · сервер {match[1]}",
                               "writable": writable})
    return result


@desktop_router.post("/internal/memory/command")
async def memory_command(payload: MemoryCommand, request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    return {"text": handle_command(request.app.state.store, ConversationIdentity.desktop(""), payload.content)}


@desktop_router.get("/internal/memory/automatic")
async def automatic_memory_status(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    return {"enabled": request.app.state.store.automatic_memory_revision(LOCAL_PROFILE) is not None}


@desktop_router.put("/internal/memory/automatic")
async def automatic_memory_set(payload: MemoryPreference, request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    request.app.state.store.set_automatic_memory(LOCAL_PROFILE, payload.enabled)
    return {"enabled": payload.enabled}


@desktop_router.get("/internal/memory", response_model=list[MemoryItem])
async def memory_list(request: Request, response: Response, subject_id: str = LOCAL_PROFILE):
    response.headers["Cache-Control"] = "no-store"
    store = request.app.state.store
    return [_memory_item(row) for row in store.memories(*_scope(store, subject_id))]


def _write_memory(payload: MemoryUpsert, store, memory_id: int | None = None):
    scope = _scope(store, payload.subject_id, write=True)
    if scope[0] != payload.source:
        raise HTTPException(403, "memory_scope_denied")
    existing = next((row for row in store.memories(*scope) if row["id"] == memory_id), None) if memory_id is not None else None
    if memory_id is not None and existing is None:
        raise HTTPException(404, "memory_not_found")
    if existing is not None and existing["kind"] == "episode":
        title, summary = (payload.title or existing["title"] or "").strip(), payload.value.strip()
        if not valid_note(title, summary):
            raise HTTPException(422, "unsafe_memory")
        result, item = store.write_memory(scope, "context", note_key("episode", title, summary), summary, "desktop_manual",
                                          edit_id=memory_id, kind="episode", title=title)
        if result == "conflict":
            raise HTTPException(409, "memory_conflict")
        if result != "saved":
            raise HTTPException(404, "memory_not_found")
        return _memory_item(item)
    if not safe_fact(payload.fact_key, payload.value) or (scope[0] == "discord" and not personal_discord_fact(payload.fact_key, payload.value)):
        raise HTTPException(422, "unsafe_memory")
    result, item = store.write_memory(scope, payload.category, payload.fact_key.strip(), payload.value.strip(), "desktop_manual", edit_id=memory_id)
    if result == "missing":
        raise HTTPException(404, "memory_not_found")
    if result == "conflict":
        raise HTTPException(409, "memory_conflict")
    return _memory_item(item)

@desktop_router.post("/internal/memory", response_model=MemoryItem)
async def memory_upsert(payload: MemoryUpsert, request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    return _write_memory(payload, request.app.state.store)


@desktop_router.patch("/internal/memory/{memory_id}", response_model=MemoryItem)
async def memory_edit(memory_id: int, payload: MemoryUpsert, request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    return _write_memory(payload, request.app.state.store, memory_id)

@desktop_router.delete("/internal/memory/{memory_id}", response_model=dict)
async def memory_delete(memory_id: int, request: Request, response: Response, subject_id: str = LOCAL_PROFILE):
    response.headers["Cache-Control"] = "no-store"
    store = request.app.state.store
    if not store.delete_memory(memory_id, _scope(store, subject_id)):
        raise HTTPException(404, "memory_not_found")
    return {"deleted": True}

@desktop_router.get("/internal/learning/pending", response_model=list[MemoryItem])
async def learning_pending(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    return [_memory_item(row) for row in request.app.state.store.pending()]

@desktop_router.post("/internal/learning/proposals", response_model=MemoryItem)
async def learning_propose(payload: LearningProposal, request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    if (payload.source, payload.subject_id) != ("local", LOCAL_PROFILE) or not safe_fact(payload.fact_key, payload.value):
        raise HTTPException(422, "unsafe_memory_proposal")
    request.app.state.store.upsert_memory(**payload.model_dump(), status="pending", created_by="external")
    item = next((item for item in request.app.state.store.pending() if item["fact_key"] == payload.fact_key), None)
    if item is None:
        raise HTTPException(409, "memory_conflict")
    return _memory_item(item)

@desktop_router.post("/internal/learning/{memory_id}/{decision}", response_model=dict)
async def learning_decide(memory_id: int, decision: Literal["approve", "reject"], request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    # This route is desktop-only, so the owner is the current trusted local user.
    store = request.app.state.store
    pending = next((row for row in store.pending() if row["id"] == memory_id), None)
    if pending is None or (decision == "approve" and not safe_fact(pending["fact_key"], pending["value"])):
        raise HTTPException(404, "memory_not_found")
    store.set_memory_status(memory_id, "approved" if decision == "approve" else "rejected")
    return {"updated": True}

@desktop_router.get("/internal/discord/status", response_model=dict)
async def discord_status(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    return {"desktop_required": True, "brain": "nero-desktop", "ready": request.app.state.lifecycle.initialized}


@desktop_router.get("/internal/profile/discord-link")
async def discord_link_status(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    return {"linked_user_id": request.app.state.store.linked_discord_user(), "pending": request.app.state.owner_link.pending()}


@desktop_router.post("/internal/profile/discord-link/start")
async def discord_link_start(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    return {"code": request.app.state.owner_link.start()}


@desktop_router.post("/internal/discord/link/claim")
async def discord_link_claim(payload: LinkClaim, request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    return {"claimed": request.app.state.owner_link.claim(payload)}


@desktop_router.post("/internal/profile/discord-link/confirm")
async def discord_link_confirm(payload: LinkConfirmation, request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    flow = request.app.state.owner_link
    if not flow.matches(payload):
        return {"confirmed": False}
    request.app.state.store.set_discord_link(payload.user_id)
    flow.cancel()
    return {"confirmed": True}


@desktop_router.delete("/internal/profile/discord-link/pending")
async def discord_link_cancel(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    request.app.state.owner_link.cancel()
    return {"cancelled": True}


@desktop_router.delete("/internal/profile/discord-link")
async def discord_link_remove(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    request.app.state.store.unlink_discord()
    request.app.state.owner_link.cancel()
    return {"unlinked": True}

@desktop_router.post("/internal/discord/memory/consent")
async def discord_memory_consent(payload: DiscordConsent, request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    request.app.state.store.set_discord_memory_consent(payload.user_id, payload.enabled)
    return {"enabled": payload.enabled}


@desktop_router.post("/internal/discord/memory/automatic")
async def discord_automatic_memory(payload: DiscordConsent, request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    if not request.app.state.store.set_automatic_memory(payload.user_id, payload.enabled):
        return {"enabled": False, "consent_required": True}
    return {"enabled": payload.enabled, "consent_required": False}


@desktop_router.post("/internal/discord/history")
async def discord_history(payload: DiscordHistoryOperation, request: Request, response: Response):
    from nero_backend.discord_history import scope_for, RULES
    response.headers["Cache-Control"] = "no-store"
    store = request.app.state.store
    identity = ConversationIdentity.discord(payload, payload.source,
        None if payload.server_id in (None, "dm") else payload.server_id, payload.channel_id, None)
    disk_scope = scope_for(identity)
    confirmation_required = payload.action == "enable" and payload.confirm is not True
    action = "status" if confirmation_required else payload.action
    state = (store.manage_all_discord_history(disk_scope, action) if payload.all_scopes else
             store.manage_discord_history(disk_scope, action, confirmed=payload.confirm))
    if action != "status":
        if payload.all_scopes:
            epochs = request.app.state.discord_history_epochs
            epochs[payload.user_id] = epochs.get(payload.user_id, 0) + 1
            for scope in list(request.app.state.recent_context.scopes):
                if scope[3] == payload.user_id:
                    request.app.state.recent_context.scopes.pop(scope, None)
        else:
            for private in (False, True):
                request.app.state.recent_context.scopes.pop((payload.source, identity.guild_id, payload.channel_id, payload.user_id, private), None)
    label = "включена" if state["enabled"] else "выключена"
    prefix = "Прочтите правила и подтвердите confirm:True. " if confirmation_required else ""
    area = ("все ваши Discord-области" if payload.all_scopes else
            f"{payload.source}, сервер {disk_scope[1]}, канал {payload.channel_id}, только вы")
    return {**state, "confirmation_required": confirmation_required,
            "text": f"{prefix}История {label}; сохранено пар: {state['pairs']}. "
                    f"Область: {area}.\n{RULES}"}


def _notes_list(rows, query: str | None, kinds: set[str]) -> str:
    if query:
        rows = matching_notes(rows, query, kinds)
    else:
        rows = list(reversed(rows))
    lines, length = [], 0
    for row in rows:
        if not valid_note(row["title"] or "", row["value"], public=row["kind"] in PUBLIC_KINDS):
            continue
        line = f"#{row['id']} · {memory_summary(row)}"
        if length + len(line) > 1600:
            lines.append("Уточните тему для поиска остальных записей.")
            break
        lines.append(line)
        length += len(line) + 1
    return "\n".join(lines) or "Подходящих записей нет."


@desktop_router.post("/internal/discord/memory/server")
async def server_memory(payload: ServerNoteOperation, request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    store = request.app.state.store
    scope = scope_for_guild(payload.guild_id)
    if payload.action != "list" and not payload.can_manage:
        raise HTTPException(403, "manage_guild_required")
    rows = [row for row in store.memories(*scope) if row["kind"] in PUBLIC_KINDS]
    if payload.action == "list":
        return {"text": _notes_list(rows, payload.title, set(PUBLIC_KINDS))}
    existing = next((row for row in rows if row["id"] == payload.entry_id), None)
    if payload.action in {"edit", "delete"} and existing is None:
        return {"text": "На этом сервере нет такой записи."}
    if payload.action == "delete":
        store.delete_memory(payload.entry_id, scope, kind=existing["kind"])
        return {"text": "Общая запись удалена."}
    if not payload.public:
        return {"text": "Подтвердите, что запись общедоступна на сервере: public=True."}
    title, summary = (payload.title or "").strip(), (payload.summary or "").strip()
    kind = existing["kind"] if existing else payload.kind
    if kind is None or not valid_note(title, summary, public=True):
        return {"text": "Укажите тип, короткую тему и общедоступное описание без личных сведений."}
    occurred_at = payload.occurred_on.isoformat() if payload.occurred_on else None
    if occurred_at is None and existing is None:
        occurred_at = now()
    outcome, _ = store.write_memory(scope, "context", note_key(kind, title, summary), summary, "discord_moderator",
                                    edit_id=existing["id"] if existing else None, kind=kind, title=title,
                                    occurred_at=occurred_at,
                                    channel_id=payload.channel_id, created_by=f"discord:{payload.user_id}")
    return {"text": "Общая запись сохранена." if outcome == "saved" else "Такая запись уже есть. Укажите её номер для правки."}


@desktop_router.post("/internal/discord/memory/episodes")
async def episode_memory(payload: EpisodeOperation, request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    store = request.app.state.store
    identity = ConversationIdentity.discord(payload, "discord_text", payload.guild_id, payload.channel_id, None)
    scope = identity.memory_scope
    rows = [row for row in store.memories(*scope) if row["kind"] == "episode"]
    if payload.action == "list":
        return {"text": _notes_list(rows, payload.title, {"episode"})}
    existing = next((row for row in rows if row["id"] == payload.entry_id), None)
    if payload.action in {"edit", "delete"} and existing is None:
        return {"text": "В вашей памяти для этого сервера нет такого эпизода."}
    if payload.action == "delete":
        store.delete_memory(payload.entry_id, scope, kind="episode")
        return {"text": "Личный эпизод удалён."}
    if not store.discord_memory_consent(payload.user_id):
        return {"text": "Для записи включите память через /nero memory-consent."}
    title, summary = (payload.title or "").strip(), (payload.summary or "").strip()
    if not valid_note(title, summary):
        return {"text": "Укажите короткую тему и резюме без приватных сведений других людей."}
    outcome, _ = store.write_memory(scope, "context", note_key("episode", title, summary), summary, "discord_text",
                                    edit_id=existing["id"] if existing else None, kind="episode", title=title,
                                    occurred_at=None if existing else now(), channel_id=payload.channel_id)
    return {"text": "Личный эпизод сохранён." if outcome == "saved" else "Такая запись уже есть. Укажите её номер для правки."}


@desktop_router.post("/internal/discord/message", response_model=DiscordResponse, response_model_exclude_unset=True)
async def discord_message(payload: DiscordMessage, request: Request, response: Response):
    """Thin Discord gateway contract. This route never contains a model fallback."""
    response.headers["Cache-Control"] = "no-store"
    from nero_backend.personality import NERO_SYSTEM_PROMPT, style_prompt
    from nero_backend.provider import ChatMessage, ChatRequest, chat_with_automatic_memory
    store = request.app.state.store
    identity = ConversationIdentity.discord(
        payload, payload.source, None if payload.server_id == "dm" else payload.server_id,
        payload.channel_id, store.linked_discord_user(),
    )
    context = {"subject_id": identity.memory_scope[1], "account_id": identity.account_id}
    private = handle_command(store, identity, payload.content) if payload.episode_topic is None else None
    if private is not None:
        return DiscordResponse(status="ok", private_text=private, **context)
    if payload.memory_only:
        return DiscordResponse(status="ok", private_text="Укажите команду «Запомни, что…», «Что ты обо мне знаешь?», «Забудь, что…» или «Обнови информацию обо мне…».", **context)
    system = f"{NERO_SYSTEM_PROMPT}\n{style_prompt(payload.personality_style)}\n{identity.model_context()}"
    if payload.episode_topic is not None:
        if not store.discord_memory_consent(identity.user_id):
            return DiscordResponse(status="ok", private_text="Для продолжения темы включите память через /nero memory-consent.", **context)
        if not matching_notes(store.memories(*identity.memory_scope), payload.episode_topic, {"episode"}, title_only=True):
            return DiscordResponse(status="ok", private_text="В этой области нет личного эпизода с такой темой.", **context)
    # Audience is part of the scope: a private episode reply must never seed voice/public text.
    scope = (payload.source, identity.guild_id, payload.channel_id, identity.user_id,
             payload.episode_topic is not None)
    recent = request.app.state.recent_context
    from nero_backend.discord_history import scope_for
    disk_scope = scope_for(identity)
    history_state = store.discord_history_state(disk_scope)
    history_epoch = request.app.state.discord_history_epochs.get(identity.user_id, 0)
    from nero_backend.context_engine import retrieve, RetrievalConsent, wire_size, input_budget
    from nero_backend.smart_router import for_request, has_pairs
    selected_registry = for_request(request.app.state.ai_registry, payload.content,
        has_history=lambda: bool(recent.scopes.get(scope)) or has_pairs(store.discord_history_pairs(disk_scope)),
        force_main=payload.episode_topic is not None)
    remaining = input_budget(selected_registry.context_window()) - wire_size([{"role": "system", "content": system},
                                           {"role": "user", "content": payload.content}]) - 1024
    retrieved = retrieve(store, identity, payload.episode_topic or payload.content,
                         consent=RetrievalConsent(), budget=remaining,
                         pairs=recent.scopes.get(scope, ()), private=payload.episode_topic is not None)
    memories = retrieved.facts
    if retrieved.guidance:
        system += "\n" + retrieved.guidance
    pairs = retrieved.pairs
    previous = [ChatMessage(role=role, content=text) for pair in pairs
                for role, text in zip(("user", "assistant"), pair)]
    result = await run_in_threadpool(chat_with_automatic_memory, ChatRequest(
        model_id=payload.model_id,
        messages=[
            ChatMessage(role="system", content=system),
            *previous,
            ChatMessage(role="user", content=payload.content),
        ],
        memories=memories,
    ), store, identity, payload.content if payload.episode_topic is None else "", selected_registry)
    if result.get("status") == "ok":
        if payload.episode_topic is not None:
            return DiscordResponse(status="ok", private_text=result["text"], **context)
        # A disable/clear (even followed by enable) revokes an in-flight turn.
        if (store.discord_history_state(disk_scope) == history_state
                and request.app.state.discord_history_epochs.get(identity.user_id, 0) == history_epoch):
            if history_state[0]:
                store.append_discord_pair(disk_scope, payload.content, result["text"], history_state[1])
            recent.accept(scope, payload.content, result["text"])
        return DiscordResponse(status="ok", text=result["text"], **context)
    if result.get("status") == "smart_route_unavailable":
        return DiscordResponse(status="ok", private_text="Smart Router: выбранная простая модель недоступна или её согласие изменилось. Проверьте назначение либо отключите Router в AI-провайдерах. Запрос не перенаправлен.", **context)
    if result.get("status") in {"key_unavailable", "network_or_protocol_error"}:
        return DiscordResponse(status="desktop_offline", **context)
    if result.get("status") == "model_context_too_small":
        return DiscordResponse(status="ok", private_text="Окно выбранной модели слишком мало для системных правил и текущего запроса. Увеличьте бюджет модели в AI-провайдерах.", **context)
    return DiscordResponse(status="provider_error", **context)


@desktop_router.post("/internal/discord/speech")
def discord_speech(payload: DiscordSpeech, request: Request):
    """The relay can request audio, never read the provider key."""
    from nero_backend import elevenlabs, resellapi
    if payload.provider in {"registered", "disabled"}:
        from nero_backend.ai_speech import configured_speech
        from nero_backend.ai_adapters import AdapterError
        try:
            if payload.provider == "disabled":
                raise AdapterError("route_not_configured")
            audio = configured_speech(request.app.state.ai_registry, payload.text, payload.voice_id, payload.model_id)
            return Response(audio, media_type="audio/mpeg", headers={"Cache-Control": "no-store"})
        except AdapterError as exc:
            return JSONResponse({"status": exc.code}, status_code=400, headers={"Cache-Control": "no-store"})
    provider = elevenlabs if payload.provider == "elevenlabs" else resellapi
    code, audio = provider.synthesize(provider.SpeechRequest(**payload.model_dump(exclude={"provider"})))
    if code != "ok":
        return JSONResponse({"status": code}, status_code=400,
                            headers={"Cache-Control": "no-store"})
    return Response(content=audio, media_type="audio/mpeg",
                    headers={"Cache-Control": "no-store"})


@router.get("/health", response_model=HealthResponse)
async def health(response: Response) -> HealthResponse:
    response.headers["Cache-Control"] = "no-store"
    return HealthResponse()


@router.get(
    "/ready",
    response_model=ReadinessResponse,
    responses={503: {"model": ReadinessResponse}},
)
async def ready(request: Request, response: Response) -> ReadinessResponse:
    response.headers["Cache-Control"] = "no-store"
    if not request.app.state.lifecycle.initialized:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return ReadinessResponse(status="not_ready")
    return ReadinessResponse(status="ready")

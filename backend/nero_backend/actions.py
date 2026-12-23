"""Desktop-owner actions. Inputs never come from model output or memory."""
from collections import deque
from datetime import datetime, timezone
import re
import threading
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError, model_validator

from nero_backend.wake_words import after_wake

AppId = Literal["notepad", "calculator", "paint"]
CATALOG = {"notepad": "Блокнот", "calculator": "Калькулятор", "paint": "Paint"}
ALIASES = {"блокнот": "notepad", "калькулятор": "calculator", "paint": "paint", "пейнт": "paint"}
router = APIRouter(prefix="/internal/actions")


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class AppAction(StrictModel):
    action: Literal["app.launch", "app.activate"]
    app_id: AppId


class VolumeAction(StrictModel):
    action: Literal["audio.volume"]
    direction: Literal["up", "down", "toggle_mute"]
    steps: int = Field(default=1, ge=1, le=5)

    @model_validator(mode="after")
    def mute_is_one_press(self):
        if self.direction == "toggle_mute" and self.steps != 1:
            raise ValueError("mute requires one press")
        return self


Action = Annotated[AppAction | VolumeAction, Field(discriminator="action")]
ACTION = TypeAdapter(Action)


class Permissions(StrictModel):
    enabled: bool = False
    launch: bool = False
    activate: bool = False
    volume: bool = False
    registered_apps: list[AppId] = Field(default_factory=list, max_length=3)


class PermissionChange(StrictModel):
    permissions: Permissions
    confirmed: bool = False


class Command(StrictModel):
    content: str = Field(min_length=1, max_length=8000)
    desktop_mode: bool  # Set by the native bridge, not extracted from the text.


MESSAGES = {
    "disabled": "Системное управление выключено в настройках разрешений.",
    "permission_denied": "Это действие не разрешено в Desktop.",
    "app_not_registered": "Сначала зарегистрируйте приложение в разрешениях Desktop.",
    "desktop_required": "Системные действия доступны в голосовом режиме Desktop.",
    "action_unavailable": "Это системное действие недоступно в первой версии.",
    "invalid_arguments": "Параметры системной команды недопустимы.",
    "launched": "Приложение запущено.",
    "activated": "Окно приложения активировано.",
    "volume_sent": "Команда громкости передана Windows.",
    "window_not_found": "Окно разрешённого приложения не найдено.",
    "activation_denied": "Windows отказала в переключении окна.",
    "unsupported_platform": "Системные действия поддерживаются только в Windows.",
    "app_unavailable": "Приложение из каталога недоступно в этой Windows.",
    "elevated_process_denied": "Запуск приложений требует запуска NERO без прав администратора.",
    "os_action_failed": "Windows не выполнила системное действие.",
}


def parse_command(content):
    text = content.strip()
    addressed = after_wake(text)
    if addressed is not None:
        text = addressed
    text = text.casefold().replace("ё", "е").strip().rstrip(".!?").strip()
    match = re.fullmatch(r"(открой|запусти|покажи|активируй)\s+(блокнот|калькулятор|paint|пейнт)", text)
    if match:
        return AppAction(action="app.launch" if match[1] in ("открой", "запусти") else "app.activate",
                         app_id=ALIASES[match[2]])
    match = re.fullmatch(r"(сделай громче|увеличь громкость|сделай тише|уменьши громкость)(?: на (\d{1,3}) шаг(?:а|ов)?)?", text)
    if match:
        return VolumeAction(action="audio.volume", direction="up" if match[1] in ("сделай громче", "увеличь громкость") else "down",
                            steps=int(match[2]) if match[2] else 1)
    if text == "переключи беззвучный режим":
        return VolumeAction(action="audio.volume", direction="toggle_mute")
    if re.match(r"^(?:открой|запусти|покажи|активируй|закрой|удали|выключи компьютер|выполни|powershell|cmd|сделай громче|сделай тише|увеличь громкость|уменьши громкость)(?:\s|$)", text):
        return "action_unavailable"
    return None


class ActionDispatcher:
    def __init__(self):
        from nero_backend.windows_actions import WindowsActions
        self.executor = WindowsActions()
        self.permissions = Permissions()
        self.lock = threading.RLock()
        self.audit = deque(maxlen=100)

    def record(self, action, status, actor="desktop_owner"):
        with self.lock:
            self.audit.append({"time": datetime.now(timezone.utc).isoformat(),
                               "action": action, "status": status, "actor": actor})

    def snapshot(self):
        with self.lock:
            return {"permissions": self.permissions.model_dump(),
                    "applications": [{"id": key, "name": name} for key, name in CATALOG.items()],
                    "capabilities": ACTION.json_schema(), "audit": list(self.audit)}

    def change_permissions(self, change, actor):
        if actor != "desktop_owner":
            raise HTTPException(403, "desktop_owner_required")
        with self.lock:
            previous, next_permissions = self.permissions, change.permissions
            grows = any(getattr(next_permissions, field) and not getattr(previous, field)
                        for field in ("enabled", "launch", "activate", "volume"))
            grows |= not set(next_permissions.registered_apps) <= set(previous.registered_apps)
            if grows and not change.confirmed:
                self.record("permissions", "confirmation_declined")
                return {"status": "confirmation_required", **self.snapshot()}
            self.permissions = next_permissions.model_copy(deep=True)
            self.record("permissions", "updated")
            return {"status": "ok", **self.snapshot()}

    def execute(self, action, actor, desktop_mode):
        # Revalidate even internal callers; no caller may introduce a shell/path.
        action = ACTION.validate_python(action.model_dump() if isinstance(action, BaseModel) else action)
        with self.lock:
            if actor != "desktop_owner":
                self.record(action.action, "source_denied", "untrusted")
                return "permission_denied"
            if not desktop_mode:
                code = "desktop_required"
            elif not self.permissions.enabled:
                code = "disabled"
            elif not getattr(self.permissions, {"app.launch": "launch", "app.activate": "activate", "audio.volume": "volume"}[action.action]):
                code = "permission_denied"
            elif isinstance(action, AppAction) and action.app_id not in self.permissions.registered_apps:
                code = "app_not_registered"
            else:
                try:
                    code = self.executor.execute(action)
                except OSError:
                    code = "os_action_failed"
            if code not in MESSAGES:
                code = "os_action_failed"
            self.record(action.action, code)
            return code

    def command(self, command, actor):
        if actor != "desktop_owner":
            raise HTTPException(403, "desktop_owner_required")
        try:
            action = parse_command(command.content)
        except ValidationError:
            action = "invalid_arguments"
        if action is None:
            return {"handled": False, "text": None, "status": "not_action"}
        if isinstance(action, str):
            code = action
            self.record("unsupported", code)
        else:
            code = self.execute(action, actor, command.desktop_mode)
        return {"handled": True, "status": code, "text": MESSAGES[code]}


def actor(request):
    return getattr(request.state, "action_actor", None)


@router.get("")
def get_actions(request: Request):
    if actor(request) != "desktop_owner":
        raise HTTPException(403, "desktop_owner_required")
    return request.app.state.actions.snapshot()


@router.put("/permissions")
def permissions(payload: PermissionChange, request: Request):
    return request.app.state.actions.change_permissions(payload, actor(request))


@router.post("/command")
def command(payload: Command, request: Request):
    return request.app.state.actions.command(payload, actor(request))

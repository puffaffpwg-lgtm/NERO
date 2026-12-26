"""Shared identity for Desktop and Discord; edit backend/personality.json only."""
import json
from pathlib import Path

_DATA = json.loads((Path(__file__).resolve().parents[1] / "personality.json").read_text(encoding="utf-8"))
NERO_SYSTEM_PROMPT = _DATA["core"]
STYLE_PROMPTS = _DATA["styles"]
DEFAULT_STYLE = _DATA["default_style"]


def style_prompt(style: str | None) -> str:
    return STYLE_PROMPTS.get(style or DEFAULT_STYLE, STYLE_PROMPTS[DEFAULT_STYLE])

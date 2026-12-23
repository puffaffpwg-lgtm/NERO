"""Recognize a direct address at the start of a transcript."""

import json
import re
import unicodedata
from pathlib import Path

_CONFIG = json.loads((Path(__file__).resolve().parents[1] / "wake_words.json").read_text(encoding="utf-8"))
_NAMES = {name.lower() for name in _CONFIG["names"]}
_LEAD_INS = set(_CONFIG["leadIns"])
_GREETINGS = set(_CONFIG["greetings"])
_TOKEN = re.compile(r"\w+(?:-\w+)*")


def _skip_separators(text: str, offset: int) -> int:
    while offset < len(text):
        char = text[offset]
        category = unicodedata.category(char)
        if not (char.isspace() or (category.startswith("P") and category != "Pc")):
            break
        offset += 1
    return offset


def after_wake(text: str) -> str | None:
    token = _TOKEN.match(text, _skip_separators(text, 0))
    if token is None:
        return None
    lead = token.group().lower()
    if lead in _LEAD_INS:
        offset = _skip_separators(text, token.end())
        if offset == token.end():
            return None
        token = _TOKEN.match(text, offset)
    if token is None or token.group().lower() not in _NAMES:
        return None
    offset = _skip_separators(text, token.end())
    if offset == token.end() and offset < len(text):
        return None
    command = text[offset:].strip()
    return command or (lead if lead in _GREETINGS else "")


def wake_diagnostic(text: str) -> str:
    """Report a match category without exposing the transcript."""
    if after_wake(text) is not None:
        return "prefix_present"
    if any(token.lower() in _NAMES for token in _TOKEN.findall(text)):
        return "wake_not_at_start"
    return "wake_absent"

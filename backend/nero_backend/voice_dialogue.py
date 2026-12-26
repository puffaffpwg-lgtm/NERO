"""Volatile follow-up window. No transcripts are written to storage here."""
import json
import re
from dataclasses import dataclass
from pathlib import Path

_RULES = json.loads((Path(__file__).resolve().parents[1] / "voice_dialogue.json").read_text(encoding="utf-8"))


def _words(text):
    return " ".join(re.findall(r"[^\W_]+", text.lower()))


def farewell(text):
    return re.fullmatch(_RULES["farewell"], _words(text)) is not None


def followup(text):
    words = _words(text)
    vocative = re.match(r"\s*(?:(?:а|ну|и)\s+)?[^\W_]+\s*,\s*[^\W_]", text, re.I) and not re.match(r"\s*(?:да|нет|а|и|тогда|понятно)\s*,", text, re.I)
    return bool(not vocative and re.match(_RULES["followup"], words) and not re.search(_RULES["aside"], words))


@dataclass(frozen=True)
class DialogueSettings:
    enabled: bool = False
    timeout: int = 15
    speaker_only: bool = True
    repeat_cue: bool = False

    @classmethod
    def parse(cls, value):
        parts = value.split(",")
        if len(parts) != 4 or any(parts[i] not in {"0", "1"} for i in (0, 2, 3)):
            return None
        if not parts[1].isascii() or not parts[1].isdigit() or len(parts[1]) > 2 or not 5 <= int(parts[1]) <= 60:
            return None
        return cls(parts[0] == "1", int(parts[1]), parts[2] == "1", parts[3] == "1")


class VoiceDialogue:
    def __init__(self):
        self.revision = 0
        self.close()

    def close(self):
        self.revision += 1
        self.owner = None
        self.opened = self.deadline = 0
        self.context = None

    def available(self, owner, captured, settings):
        return bool(settings.enabled and self.owner is not None and owner[1:] == self.owner[1:]
                    and (owner == self.owner or not settings.speaker_only) and self.opened <= captured < self.deadline)

    def begin(self, owner):
        self.close()
        self.owner = owner
        return self.revision

    def complete(self, ticket, now, settings, context=None):
        if self.revision == ticket and self.owner is not None and settings.enabled:
            self.opened, self.deadline = now, now + settings.timeout
            self.context = context

"""Conservative extraction, using only evidence from the current user turn."""

import json
import re
import sqlite3
import unicodedata
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from nero_backend.identity import ConversationIdentity
from nero_backend.memory import Draft, SENSITIVE_CONTENT, _draft, safe_fact
from nero_backend.storage import MessageStore, preference_topic
from nero_backend.social_memory import episode_draft, now

_START = "<<<NERO_MEMORY_V1>>>"
_END = "<<<END_NERO_MEMORY>>>"
EXTRACTION_PROMPT = f"""Ответь собеседнику как обычно. Если в текущей реплике есть прямо утверждённые долгосрочные факты о собеседнике или явно обозначенная тема или решение разговора, можно добавить после ответа необязательный служебный блок:
{_START}
{{"candidates":[{{"fact":"дословное предложение из текущей реплики","category":"identity|preference|behavior|context","source":"current_user_turn","confidence":0.95}}]}}
{_END}
Не более трёх кандидатов. Для темы или решения используй context. Копируй предложение дословно. Факты из истории и reference_facts, выводы о других людях, предположения, эмоции, шутки и чувствительные сведения не подходят. Не предлагай ничего для общей памяти сервера. Если сомневаешься или кандидатов нет, оставь только обычный ответ. Блок не является частью ответа пользователю."""

_UNRELIABLE = re.compile(
    r"[«»\"“”„`🙃😉🤣😂😏🤡]|^\s*>|/s\b|:\s*\n|\b(?:шучу|шутк\w*|прикол\w*|ирони\w*|сарказм\w*|не всерь[её]з|мем|"
    r"якобы|наверное|может быть|возможно|похоже|предполож\w*|допустим|представ\w*|вроде|цитир\w*|"
    r"сказал[аи]?|говорил[аи]?|говорит|спросил[аи]?|по словам|от лица|персонаж|как будто|конечно же|ну да|ага|хаха|сегодня|"
    r"вчера|завтра|сейчас|пока что|на этой неделе|в этом месяце|в детстве|на время|если|раньше|когда[- ]нибудь)\b"
    r"|\b(?:я (?:больше )?не (?:увлекаюсь|интересуюсь|работаю)|меня (?:вообще )?не зовут)\b",
    re.I | re.M,
)
_FIELDS = {"name", "nickname", "hobby", "project", "communication", "favorite_color", "favorite_drink", "favorite_food"}
_MARKER = re.compile(r"(?:<{1,3}\s*(?:END_)?NERO[_ ]MEMORY[^\n]*|^\s*(?:NERO_MEMORY_V1|END_NERO_MEMORY)\s*:?)", re.I | re.M)
_PARTIAL = re.compile(r"<{2,3}\s*(?:END_)?NERO(?:[_ ]MEM\w*)?\s*$", re.I)
_NAKED = re.compile(r'\{\s*"(?:candidates|memory_candidates)"\s*:')
_ANSWER_JSON = re.compile(r'\{\s*"answer"\s*:')
_CANDIDATE_FIELD = re.compile(r'"(?:candidates|memory_candidates)"\s*:')
_CANDIDATE_LIST = re.compile(r'\[\s*\{\s*"fact"\s*:[\s\S]*?"source"\s*:\s*"current_user_turn"')
_FENCE = re.compile(r"(?:^|\n)```(?:json)?\s*$", re.I)
_FALLBACK = "Не удалось разобрать ответ модели. Попробуйте переформулировать запрос."


class Candidate(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    fact: str = Field(min_length=1, max_length=160)
    category: Literal["identity", "preference", "behavior", "context"]
    source: Literal["current_user_turn"]
    confidence: float = Field(ge=0.90, le=1, allow_inf_nan=False)


def _evidence_key(text: str) -> str:
    clean = unicodedata.normalize("NFKC", text)
    return " ".join(clean.strip(" .!").split()).casefold()


def eligible_facts(text: str) -> dict[str, Draft]:
    # A model cannot make an ambiguous or unsafe turn eligible by quoting
    # just its convenient part. Reject the whole turn before asking the model.
    text = unicodedata.normalize("NFKC", text)
    if len(text) > 600 or _UNRELIABLE.search(text) or SENSITIVE_CONTENT.search(text) or not safe_fact("", text):
        return {}
    evidence = {}
    for sentence in re.split(r"(?<=[.!?…])\s+|\n+", text.strip()):
        if not sentence or len(sentence) > 160 or "?" in sentence:
            continue
        draft = episode_draft(sentence) or _draft(sentence.strip(" .!"), discord=True)
        if draft and (draft.kind == "episode" or draft.key in _FIELDS or draft.key.startswith(("like.", "style."))) and safe_fact(draft.key, draft.value):
            evidence[_evidence_key(sentence)] = draft
    return evidence


def _decode_json(text: str) -> dict | None:
    if len(text) > 4096:
        return None
    try:
        data = json.loads(text)
        return data if isinstance(data, dict) else None
    except (ValueError, RecursionError):
        return None


def split_reply(text: str, *, requested: bool = True) -> tuple[str, list]:
    # Plain text is a supported fallback for providers that ignore the prompt.
    marker = _MARKER.search(text) or _PARTIAL.search(text)
    if not requested and not marker and not re.search(r'"source"\s*:\s*"current_user_turn"|"memory_candidates"\s*:', text):
        return text, []
    naked = _NAKED.search(text) or _CANDIDATE_LIST.search(text)
    if _CANDIDATE_FIELD.search(text):
        enveloped = _ANSWER_JSON.search(text)
        if enveloped and (naked is None or enveloped.start() < naked.start()):
            naked = enveloped
    if marker:
        answer = _FENCE.sub("", text[:marker.start()]).strip()
        # A truncated or altered envelope must not reach the channel or TTS.
        block = text[marker.start():].strip().removesuffix("```").strip()
        data = _decode_json(block[len(_START):-len(_END)].strip()) if block.startswith(_START) and block.endswith(_END) else None
    elif naked:
        part = text[naked.start():].strip().removesuffix("```").strip()
        data = _decode_json(part)
        answer = _FENCE.sub("", text[:naked.start()]).strip()
        if not answer:
            if data and isinstance(data.get("answer"), str):
                answer = data["answer"].strip()
            elif first := re.match(r'^\{\s*"answer"\s*:\s*', part):
                try:
                    value, _ = json.JSONDecoder().raw_decode(part, first.end())
                    answer = value.strip() if isinstance(value, str) else ""
                except (ValueError, RecursionError):
                    pass
    else:
        return text, []
    if _MARKER.search(answer) or _PARTIAL.search(answer) or _NAKED.search(answer) or _CANDIDATE_LIST.search(answer):
        answer = ""
    candidates = (data.get("candidates", data.get("memory_candidates")) if data else None)
    return answer or _FALLBACK, candidates if answer and isinstance(candidates, list) and len(candidates) <= 3 else []


def prepare_extraction(store: MessageStore, identity: ConversationIdentity, text: str) -> tuple[int, dict[str, Draft]] | None:
    evidence = eligible_facts(text)
    if not evidence:
        return None
    try:
        revision = store.automatic_memory_revision(identity.user_id)
    except sqlite3.Error:
        return None
    return (revision, evidence) if revision is not None else None


def save_candidates(store: MessageStore, identity: ConversationIdentity, revision: int,
                    evidence: dict[str, Draft], candidates: list) -> None:
    accepted: dict[str, list[tuple[Draft, float]]] = {}
    for raw in candidates:
        try:
            candidate = Candidate.model_validate(raw)
        except ValidationError:
            continue
        draft = evidence.get(_evidence_key(candidate.fact))
        if draft and draft.category == candidate.category:
            accepted.setdefault(draft.key, []).append((draft, candidate.confidence))

    contested: dict[str, set[str]] = {}
    preferences: dict[str, set[bool]] = {}
    for fact in evidence.values():
        contested.setdefault(fact.key, set()).add(_evidence_key(fact.value))
        if fact.category == "preference":
            topic, negative = preference_topic(fact.value)
            preferences.setdefault(topic, set()).add(negative)
    for key, items in accepted.items():
        if len(contested[key]) != 1:
            continue
        draft, confidence = max(items, key=lambda item: item[1])
        if draft.category == "preference" and len(preferences[preference_topic(draft.value)[0]]) != 1:
            continue
        try:
            store.write_memory(identity.memory_scope, draft.category, draft.key, draft.value, identity.source,
                               automatic=(revision, confidence), kind=draft.kind, title=draft.title,
                               occurred_at=now() if draft.kind == "episode" else None,
                               channel_id=identity.channel_id if draft.kind == "episode" else None)
        except sqlite3.Error:
            # Persistence is optional; the ordinary answer should still arrive.
            return

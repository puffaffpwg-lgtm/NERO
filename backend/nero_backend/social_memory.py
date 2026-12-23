"""Server notes, private episodes and bounded conversation context."""

import hashlib
import json
import re
from datetime import datetime, timezone

from nero_backend.identity import ConversationIdentity
from nero_backend.memory import Draft, SENSITIVE_CONTENT, STYLE_PREFERENCES, _terms, relevant_facts, safe_fact
from nero_backend.storage import MessageStore, normalized_fact

PUBLIC_KINDS = {"meme": "Локальный мем", "event": "Событие сервера", "community": "Контекст сообщества"}
MEMORY_BUDGET = 768  # UTF-8 bytes, a conservative upper bound for common byte-based tokenizers.
_PRIVATE = re.compile(r"@|https?://|\b(?:личн\w*|приват\w*|закрыт\w*|конфиденц\w*|парол\w*|"
                      r"его|её|их|родител\w*|пациент\w*|диагноз\w*|адрес\w*|телефон\w*)\b|\d{7,}", re.I)
_PERSONAL = re.compile(r"\b(?:я|меня|мне|мой|моя|моё|мои|он|она|они|собеседник|пользователь|участник\w*|зовут|лс|личк\w*|"
                       r"настроени\w*|обидел\w*|ненавид\w*|психолог\w*|лечится|женат\w*|замуж\w*|жив[её]т|родил\w*|болеет)\b", re.I)
_PERSONAL_TOPIC = re.compile(r"\b(?:биографи\w*|семь\w*|самочувстви\w*|родственни\w*|личность|отношения)\b", re.I)
_DECISION = re.compile(r"(?:для проекта|по теме)\s+(.{2,64}?)(?:\s*[,;:—-]\s*|\s+)(?:мы решили|решили|решено|я решил[а]?)\s+(.{3,96})", re.I)
_DISCUSSION = re.compile(r"(?:давай обсудим|обсудим|мы обсудили|мы обсуждали)\s+(?:тему\s+)?(.{2,64})", re.I)
_FILLER = _terms("проект проекте тема теме обсудим продолжим прошлый сервер факт событие память недавний говорили решили собеседник сообщение решение")


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def scope_for_guild(guild_id: str) -> tuple[str, str]:
    return "guild", f"guild:{guild_id}"


def valid_note(title: str, summary: str, *, public: bool = False) -> bool:
    combined = f"{title} {summary}"
    return (2 <= len(title) <= 72 and 3 <= len(summary) <= 250 and bool(normalized_fact(title))
            and not any(ord(ch) < 32 for ch in combined) and not re.search(r"<|>|`", combined)
            and safe_fact(title, summary) and not SENSITIVE_CONTENT.search(combined) and not _PRIVATE.search(combined)
            and (not public or not _PERSONAL.search(combined)))


def episode_draft(text: str) -> Draft | None:
    text = text.strip(" .!")
    if match := _DECISION.fullmatch(text):
        title, detail = match.groups()
        summary = f"Собеседник сообщил о решении: {detail.strip()}."
    elif match := _DISCUSSION.fullmatch(text):
        title = match[1]
        summary = "Собеседник обозначил тему для разговора."
    else:
        return None
    title = title.strip(" .!")
    if not valid_note(title, summary) or _PERSONAL.search(title) or _PERSONAL_TOPIC.search(title):
        return None
    return Draft(note_key("episode", title, summary), "context", summary, "episode", title)


def note_key(kind: str, title: str, summary: str) -> str:
    evidence = normalized_fact(title)
    if kind == "episode":
        evidence += "\0" + normalized_fact(summary)
    return f"{kind}." + hashlib.sha256(evidence.encode()).hexdigest()[:20]


def memory_summary(row) -> str:
    label = PUBLIC_KINDS.get(row["kind"], "Личный эпизод")
    date = (row["occurred_at"] or row["created_at"])[:10]
    return f"{label} · {row['title']} ({date}): {row['value']}"


def matching_notes(rows, query: str, kinds: set[str], *, title_only: bool = False):
    terms = _terms(query) - _FILLER
    if not terms:
        return []
    ranked = []
    for row in rows:
        if row["kind"] not in kinds or not valid_note(row["title"] or "", row["value"], public=row["kind"] in PUBLIC_KINDS):
            continue
        score = 3 * len(terms & _terms(row["title"]))
        if not title_only:
            score += len(terms & (_terms(row["value"]) - _FILLER))
        if score:
            ranked.append((score, row["occurred_at"] or row["created_at"], row["id"], row))
    return [entry[-1] for entry in sorted(ranked, reverse=True)]


def memory_context(store: MessageStore, identity: ConversationIdentity, query: str, *, private: bool = False,
                   room: int = MEMORY_BUDGET) -> tuple[list[str], str]:
    consent = identity.source == "desktop" or store.discord_memory_consent(identity.user_id)
    own = store.memories(*identity.memory_scope) if consent else []
    audience_private = identity.source == "desktop" or (identity.source == "discord_text" and (private or identity.guild_id is None))
    style = {}
    for row in own:
        if row["kind"] != "personal":
            continue
        key, value = row["fact_key"], row["value"].casefold()
        if key == "communication":
            # A previously confirmed style choice can predate the separate slots.
            for slot, choices in STYLE_PREFERENCES.items():
                if value in choices:
                    style.setdefault(slot, choices[value])
        elif key in STYLE_PREFERENCES and value in STYLE_PREFERENCES[key]:
            style[key] = STYLE_PREFERENCES[key][value]
    guidance = ("Настрой форму ответа в пределах выбранной личности NERO. Не раскрывай источник настроек. "
                + " ".join(style.values())) if style else ""
    if not audience_private and any(row["kind"] == "episode" for row in own):
        guidance += " Отвечай без повторного знакомства. Не упоминай историю или наличие личных записей."
    context = []
    if audience_private and consent:
        episodes = matching_notes(own, query, {"episode"}, title_only=private)
        if episodes:
            guidance += " Если собеседник возвращается к теме, продолжи её с учётом дат и различай сообщённые решения и вопросы."
            context.extend(memory_summary(row) for row in episodes[:2])
    if identity.guild_id is not None:
        social = matching_notes(store.memories(*scope_for_guild(identity.guild_id)), query, set(PUBLIC_KINDS))
        context.extend(memory_summary(row) for row in social[:2])
    context.extend(relevant_facts(store, identity, query, room))
    # Account for the exact UTF-8 representation forwarded by the provider,
    # including JSON escaping and the derived style instruction.
    budget = min(room, MEMORY_BUDGET)
    selected = []
    for item in context:
        tentative = [*selected, item]
        if len(guidance.encode()) + len(json.dumps({"reference_facts": tentative}, ensure_ascii=False).encode()) <= budget:
            selected = tentative
        if len(selected) == 4:
            break
    return selected, guidance if len(guidance.encode()) <= budget else ""

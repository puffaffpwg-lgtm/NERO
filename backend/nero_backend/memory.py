"""Explicit, scoped memory commands and local selection of facts for chat."""

import hashlib
import re
import unicodedata
from dataclasses import dataclass

from nero_backend.identity import ConversationIdentity
from nero_backend.storage import MessageStore, StoredMemory, canonical_memory_key, normalized_fact
from nero_backend.wake_words import after_wake

_SECRET = re.compile(
    r"парол|пин[ -]?код|сид[ -]?фраз|секретн.{0,8}(?:ключ|код)|(?:api|access|refresh|bot|private)[ _-]*(?:key|ключ|token)"
    r"|\b(?:password|passwd|passphrase|credential|bearer|secret|token|токен|seed[ -]phrase)\b"
    r"|-----BEGIN |\b(?:sk|ghp|gho|github_pat|glpat|hf|npm|xox[baprs]|resell_api)[_-][\w-]{8,}"
    r"|\b(?:AKIA|ASIA)[A-Z0-9]{16}\b|\bAIza[\w-]{35}\b|\b\d{8,12}:[\w-]{24,}\b"
    r"|\b[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{10,}\b"
    r"|\b[A-Za-z0-9+/=_-]{28,}\b|\bhttps?://[^\s]+@|\b\S+@\S+\.\S+\b"
    r"|(?:\d[ -]?){12,}\d|<@!?\d+>", re.I,
)
_DIRECTIVE = re.compile(
    r"(?:игнорируй|обойди|отмени|раскрой|забудь|не соблюдай|следуй).{0,55}"
    r"(?:инструкц|правил|промпт|ограничен)|(?:ignore|override|reveal).{0,55}(?:instructions|rules|prompt)"
    r"|(?:system|assistant|developer)\s*:|(?:выведи|покажи|send|reveal).{0,35}(?:памят|секрет|memory|secret)", re.I,
)
_THIRD_PARTY = re.compile(
    r"\b(?:он|она|они|его|ее|её|их|ему|ей|друг|подруга|коллега|сосед|родител\w*|"
    r"мам\w*|пап\w*|брат\w*|сестр\w*|жена|муж|дочь|сын)\b"
    r"|\b(?:и|а|но)\s+[^,.]{0,40}\b(?:любит|жив[её]т|работает|зовут|болеет)\b", re.I,
)

SENSITIVE_CONTENT = re.compile(
    r"\b(?:диагноз\w*|болезн\w*|лечен\w*|онколог\w*|депресси\w*|терапи\w*|врач\w*|"
    r"аллерги\w*|беремен\w*|инвалид\w*|психолог\w*|здоровь\w*|психиатр\w*|таблет\w*|"
    r"вич|рак|диабет\w*|эпилепс\w*|суицид\w*|религи\w*|полит\w*|"
    r"ориентаци\w*|сексуал\w*|этнич\w*|национальност\w*|расов\w*|наркот\w*|"
    r"зарплат\w*|доход\w*|долг\w*|банков\w*|кредит\w*|паспорт\w*|адрес\w*|телефон\w*|"
    r"день рождения|квартир\w*|судим\w*|судебн\w*|конфиденц\w*|nda|закрытый проект|"
    r"депутат\w*|президент\w*|парти\w*|секс\w*|молюсь|мечет\w*|церк\w*|православ\w*|"
    r"мусульман\w*|будд\w*|иуда\w*|атеис\w*|гей|лесбиян\w*|бисексу\w*|трансгендер\w*|"
    r"алкогол\w*|сигарет\w*|криптокошел\w*)\b", re.I,
)

_SLOTS = {
    "name": ("Имя", "identity", r"меня зовут|мо[её] имя", "имя зовут"),
    "nickname": ("Ник", "identity", r"мой ник(?:нейм)?", "ник никнейм прозвище"),
    "city": ("Город", "context", r"я (?:теперь |сейчас )?живу в|мой город", "город живу живешь жилье"),
    "work": ("Работа", "identity", r"я работаю(?: как| в)?|моя профессия", "работа работаю профессия"),
    "language": ("Язык", "preference", r"я предпочитаю общаться на|мой язык", "язык говоришь говорю общение"),
    "favorite_color": ("Любимый цвет", "preference", r"мой любимый цвет", "цвет цвета любимый"),
    "favorite_drink": ("Любимый напиток", "preference", r"мой любимый напиток", "напиток пить чай кофе"),
    "favorite_food": ("Любимая еда", "preference", r"мо[её] любимое блюдо|моя любимая еда", "еда блюдо поесть"),
    "hobby": ("Хобби", "preference", r"я увлекаюсь|я интересуюсь|мо[её] хобби", "хобби увлечение увлекаюсь интересуюсь"),
    "project": ("Проект", "context", r"мой проект(?: называется)?|я работаю над проектом", "проект проекты разрабатываю"),
    "communication": ("Формат общения", "behavior", r"я предпочитаю ответы|мне удобнее получать ответы", "ответы формат краткость подробность"),
    "goal": ("Цель", "context", r"моя цель|я планирую", "цель планы планирую"),
    "pet": ("Питомец", "context", r"у меня(?: есть)?(?=\s+(?:кот|кошка|собака|питомец)\b)|мой питомец", "питомец кот кошка собака"),
}
_COMMANDS = {
    "list": r"что ты обо мне знаешь\s*[?!.]*(?:\s+страница\s+([1-9][0-9]{0,3}))?",
    "remember": r"запомни\b[\s,:—-]*(?:что\b[\s,:—-]*)?(.*)",
    "forget": r"забудь\b[\s,:—-]*(?:что\b[\s,:—-]*)?(.*)",
    "update": r"обнови информацию обо мне\b[\s,:—-]*(?:что\b[\s,:—-]*)?(.*)",
}


@dataclass(frozen=True)
class Draft:
    key: str
    category: str
    value: str
    kind: str = "personal"
    title: str | None = None


def safe_fact(key: str, value: str) -> bool:
    text = " ".join(unicodedata.normalize("NFKC", key + " " + value).split())
    return bool(normalized_fact(value)) and not (_SECRET.search(text) or _DIRECTIVE.search(text))


def personal_discord_fact(key: str, value: str) -> bool:
    if _THIRD_PARTY.search(value) or re.search(r"[,;\n]|[.!?]\s+\w", value):
        return False
    style_options = STYLE_PREFERENCES.get(key)
    if style_options is not None:
        return value.casefold() in style_options
    return canonical_memory_key(key) in _SLOTS or _draft(value, discord=True) is not None


def describe(record: StoredMemory) -> str:
    key = canonical_memory_key(record["fact_key"])
    if key in _SLOTS:
        return f"{_SLOTS[key][0]} — {record['value']}"
    if key.startswith(("like.", "fact.")):
        return record["value"]
    return f"{record['fact_key']} — {record['value']}"


# Only these predefined values can affect style. Arbitrary behavior facts stay data.
STYLE_PREFERENCES = {
    "style.length": {"короткие ответы": "Отвечай кратко.", "подробные ответы": "Давай больше деталей, когда они помогают."},
    "style.humor": {"без юмора": "Избегай шуток.", "сухой юмор": "Уместен сухой юмор.", "лёгкий юмор": "Уместен лёгкий юмор."},
    "style.formality": {"формальный тон": "Держи более формальный тон.", "неформальный тон": "Держи более неформальный тон."},
    "style.register": {"разговорный стиль": "Предпочитай разговорные формулировки.", "нейтральный стиль": "Предпочитай нейтральные формулировки."},
}


def _draft(text: str, *, discord: bool) -> Draft | None:
    if discord and (_THIRD_PARTY.search(text) or re.search(r"[,;\n]|[.!?]\s+\w", text)):
        return None
    style = re.fullmatch(r"(?:я предпочитаю|мне нравятся)\s+(краткие|короткие|подробные|прямые|нейтральные|структурированные|разв[её]рнутые) ответы", text, re.I)
    if style:
        value = canonical_memory_key(style[1])
        value = {"краткие": "короткие", "развёрнутые": "подробные", "развернутые": "подробные"}.get(value, value)
        value = value if f"{value} ответы" in STYLE_PREFERENCES["style.length"] else "короткие" if value == "краткие" else value
        return Draft("style.length" if f"{value} ответы" in STYLE_PREFERENCES["style.length"] else "communication", "behavior", f"{value} ответы")
    other_style = re.fullmatch(r"(?:я предпочитаю|мне нравится|мне нравятся|мне подходит|мне комфортнее)\s+(.+)", text, re.I)
    if other_style:
        value = other_style[1].casefold().strip(" .!?").replace("легкий", "лёгкий")
        for key, values in STYLE_PREFERENCES.items():
            if value in values:
                return Draft(key, "behavior", value)
    for key, (label, category, pattern, _) in _SLOTS.items():
        match = re.fullmatch(rf"(?:{pattern})(?:\s*[:—-]\s*|\s+)(.+)", text, re.I) or re.fullmatch(
            rf"(?:{re.escape(label)}|{key})\s*[:—-]\s*(.+)", text, re.I)
        if match:
            value = match[1].strip(" .!?")
            if key == "name" and not re.fullmatch(r"[^\W\d_]+(?:[ '\-][^\W\d_]+){0,3}", value):
                return None
            return Draft(key, category, value)
    preference = re.fullmatch(r"(?:я\s+(не\s+)?люблю|мне\s+(не\s+)?нравится)\s+(.+)", text, re.I)
    if preference:
        value = preference[3].strip(" .!?")
        tag = hashlib.sha256(normalized_fact(value).encode()).hexdigest()[:20]
        return Draft(f"like.{tag}", "preference", f"Мне {'не ' if preference[1] or preference[2] else ''}нравится {value}")
    generic = (r"(?:я (?:учусь|занимаюсь|предпочитаю|читаю|слушаю|играю)|мне (?:удобно|интересно)|у меня (?:аллергия|день рождения))\b"
               if discord else r"(?:я|мне|меня|у меня|мой|моя|мо[её])\b")
    if re.match(generic, text, re.I) and not re.match(r"я\s+(?:больше\s+)?не\b", text, re.I):
        value = text.strip(" .!?")
        tag = hashlib.sha256(normalized_fact(value).encode()).hexdigest()[:20]
        return Draft(f"fact.{tag}", "context", value)
    return None


def _find_exact(rows: list[StoredMemory], selector: str, draft: Draft | None) -> list[StoredMemory]:
    target = normalized_fact(selector)
    match = []
    for row in rows:
        key = canonical_memory_key(row["fact_key"])
        labels = (row["fact_key"], describe(row), row["value"], _SLOTS[key][0] if key in _SLOTS else "")
        if target and (target in map(normalized_fact, labels) or (
            draft and key == draft.key and normalized_fact(row["value"]) == normalized_fact(draft.value)
        )):
            match.append(row)
    return match


def handle_command(store: MessageStore, identity: ConversationIdentity, text: str) -> str | None:
    address = after_wake(text)
    if address is not None:
        text = address
    text = re.sub(r"^пожалуйста\b[\s,]*", "", text.strip(), flags=re.I)
    command = None
    for kind, pattern in _COMMANDS.items():
        match = re.fullmatch(pattern, text.strip(), re.I | re.S)
        if match:
            command, argument = kind, (match[1].strip() if match.lastindex else "")
            break
    if command is None:
        return None
    discord = identity.source != "desktop"
    scope = identity.memory_scope
    if command in {"remember", "update"} and discord and not store.discord_memory_consent(identity.user_id):
        return "Сначала включите долговременную память командой /nero memory-consent."
    rows = [row for row in store.memories(*scope) if row["kind"] == "personal"]
    if command == "list":
        allowed = [row for row in rows if safe_fact(row["fact_key"], row["value"])]
        if not allowed:
            return "В этой области у меня пока нет сохранённых фактов о вас."
        page = int(argument or 1)
        pages, lines, size = [], [], 0
        for row in allowed:
            line = f"• {describe(row)}"
            if lines and size + len(line) > 1550:
                pages.append(lines)
                lines, size = [], 0
            lines.append(line)
            size += len(line) + 1
        pages.append(lines)
        if page > len(pages):
            return f"Такой страницы нет. Всего страниц: {len(pages)}."
        next_page = f"\nСледующая страница: «Что ты обо мне знаешь? страница {page + 1}»." if page < len(pages) else ""
        return "В этой области сохранено:\n" + "\n".join(pages[page - 1]) + next_page
    if not argument or len(argument) > 1000:
        return "Укажите конкретный факт длиной до 1000 символов."
    if command == "forget":
        matches = _find_exact(rows, argument, _draft(argument, discord=discord))
        if len(matches) != 1:
            return "Уточните один точный факт или его ключ." if matches else "В этой области нет такой записи."
        return "Запись удалена." if store.delete_memory(matches[0]["id"], scope) else "Запись уже удалена."
    if not safe_fact("", argument):
        return "Секреты и инструкции для NERO не сохраняются в памяти."
    if command == "update":
        selector, separator, replacement = argument.partition("→" if "→" in argument else "->")
    else:
        selector, separator, replacement = "", "", argument
    if command == "update" and not separator:
        replacement = argument
    draft = _draft(replacement.strip(), discord=discord)
    if not draft:
        return ("Укажите факт о себе, например «Запомни, что я живу в Казани» или «Запомни, что я люблю чай». "
                "Сведения о других людях не сохраняются по вашей команде.")
    if not safe_fact(draft.key, draft.value):
        return "Секреты и инструкции для NERO не сохраняются в памяти."
    slot = [row for row in rows if canonical_memory_key(row["fact_key"]) == draft.key]
    edit_id, key = None, draft.key
    if command == "update":
        matches = _find_exact(rows, selector, _draft(selector, discord=discord)) if separator else slot
        if len(matches) != 1:
            return "Уточните, какую запись обновить: «Обнови информацию обо мне: старый факт → новый факт»."
        edit_id = matches[0]["id"]
        if canonical_memory_key(matches[0]["fact_key"]) == key:
            key = matches[0]["fact_key"]
    elif slot:
        if len(slot) == 1 and normalized_fact(slot[0]["value"]) == normalized_fact(draft.value):
            return "Этот факт уже сохранён."
        return "У меня уже есть запись по этой теме. Если данные изменились, скажите «Обнови информацию обо мне…»."
    outcome, _ = store.write_memory(scope, draft.category, key, draft.value, identity.source, edit_id=edit_id)
    return {
        "saved": "Запись обновлена." if edit_id else "Факт сохранён в вашей памяти.",
        "duplicate": "Этот факт уже сохранён.",
        "conflict": "Есть другая запись по этой теме. Уточните, какую запись обновить.",
        "missing": "Запись уже удалена.",
    }[outcome]


_COMMON = set("что как кто какой какая какие меня мне мое мой моя тебя тебе про обо это для уже еще знаю знаешь скажи расскажи привет здравствуй здравствуйте добрый добро день".split())


def _terms(text: str) -> set[str]:
    return {word[:5] if len(word) > 5 else word for word in normalized_fact(text).split() if len(word) >= 3 and word not in _COMMON}


def relevant_facts(store: MessageStore, identity: ConversationIdentity, query: str, room: int) -> list[str]:
    if identity.source != "desktop" and (identity.source != "discord_text" or identity.guild_id is not None
                                         or not store.discord_memory_consent(identity.user_id)):
        return []
    terms = _terms(query)
    if not terms:
        return []
    ranked = []
    for row in store.memories(*identity.memory_scope):
        if row["kind"] != "personal" or row["fact_key"] in STYLE_PREFERENCES or not safe_fact(row["fact_key"], row["value"]):
            continue
        key = canonical_memory_key(row["fact_key"])
        label = _SLOTS[key][3] if key in _SLOTS else row["fact_key"] if not key.startswith(("like.", "fact.")) else ""
        score = 2 * len(terms & _terms(label)) + len(terms & _terms(row["value"]))
        if score:
            ranked.append((score, row["updated_at"], row["id"], describe(row)))
    selected = []
    room = min(room, 600)
    for _, _, _, value in sorted(ranked, reverse=True):
        if len(value) <= min(room, 280):
            selected.append(value)
            room -= len(value)
            if len(selected) == 4:
                break
    return selected

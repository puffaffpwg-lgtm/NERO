"""Discord transcript policy, independent of facts, activation and audio."""
import re

DAYS = 30
SCOPE_PAIRS = 200
USER_PAIRS = 2000
PAIR_CHARS = 12000

RULES = (
    "Это отдельное согласие на текстовую историю, не на факты. Только ваши принятые обычные обращения "
    "и ответы NERO в выбранном источнике/сервере/канале; голос — только текст, без аудио. "
    "История хранится локально в NERO Desktop: 200 пар на область, 2000 на аккаунт, до 12000 символов на пару; "
    "при превышении числа пар удаляются старейшие. После 30 дней пары исключаются из контекста; "
    "просроченное удаляется при запуске, status или новой записи. Приватные команды, личные эпизоды, распознаваемые "
    "секреты и чувствительные сведения пропускаются; фильтр не гарантирует обнаружение всех личных данных. "
    "Релевантные пары могут передаваться выбранному LLM-провайдеру для вашего следующего обращения "
    "только в той же области. Ответ виден участникам этого канала, в Voice может быть озвучен. "
    "disable закрывает доступ и очищает RAM этой области, сохранённое остаётся до срока или clear. "
    "clear удаляет вашу историю этой области и выключает её. Факты и Desktop-история не затрагиваются. "
    "Если канал недоступен: action:disable или clear с all_scopes:True из любого канала/ЛС действует на все ваши области. "
    "Для включения после прочтения: /nero history action:enable source:выбранный_источник confirm:True."
)


def checked_scope(scope):
    source, guild, channel, user = scope
    def valid_id(value):
        return isinstance(value, str) and re.fullmatch(r"[1-9][0-9]{0,19}", value) and int(value) <= (1 << 64) - 1
    if (source not in {"discord_text", "discord_voice"} or not valid_id(channel) or not valid_id(user)
            or not (valid_id(guild) or (guild == "dm" and source == "discord_text"))):
        raise ValueError("invalid_history_scope")
    return source, guild, channel, user


def scope_for(identity):
    return checked_scope((identity.source, identity.guild_id or "dm", identity.channel_id, identity.user_id))


def allowed_transcript_pair(user, assistant):
    from nero_backend.context_engine import allowed_pair
    from nero_backend.memory import _THIRD_PARTY
    from nero_backend.social_memory import _PRIVATE
    text = user + "\n" + assistant
    return (len(user) + len(assistant) <= PAIR_CHARS and allowed_pair((user, assistant))
            and not _PRIVATE.search(text) and not _THIRD_PARTY.search(text)
            and not re.search(r"(?:^|\s)/\w|\b(?:меня зовут|мо[её] имя|мой ник\w*|я живу|родил\w*|"
                              r"имя участника|user_id|guild_id|channel_id|discord[ -]?id|my name|i live|"
                              r"my username|real name|birthday|date of birth|confidential|off the record|"
                              r"do not save|не сохраняй|не запоминай|между нами)\b", text, re.I))

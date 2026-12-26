"""Local lexical retrieval. No embeddings, model calls, writes or activation.

Budget units are UTF-8 bytes of JSON messages (conservative token estimate,
not measured tokens). Unknown model context windows are never inferred.
"""
import json
import re
from dataclasses import dataclass

from nero_backend.memory import _COMMANDS, SENSITIVE_CONTENT, safe_fact
from nero_backend.recent_context import POLICY
from nero_backend.social_memory import memory_context
from nero_backend.wake_words import after_wake

WIRE_BYTES = 36_000
OUTPUT_RESERVE = 1024


def wire_size(messages):
    # Include JSON escaping, roles and message framing; leave a fixed allowance
    # for protocol wrappers. One byte per estimated token is deliberately costly.
    return len(json.dumps(messages, ensure_ascii=False).encode("utf-8")) + 512


def input_budget(context_tokens=None):
    return min(WIRE_BYTES, max(0, context_tokens - OUTPUT_RESERVE)) if context_tokens is not None else WIRE_BYTES


def whole_pairs(messages):
    pending = None
    for message in messages:
        role, text = message["role"], message["content"]
        if role == "user":
            pending = text
        elif role == "assistant" and pending is not None:
            yield pending, text
            pending = None
        else:
            pending = None


def allowed_pair(pair):
    user, assistant = pair
    addressed = after_wake(user)
    command = re.sub(r"^пожалуйста\b[\s,]*", "", addressed.strip() if addressed is not None else user.strip(), flags=re.I)
    return (all(text and len(text) <= 8000 and safe_fact("", text)
                and not SENSITIVE_CONTENT.search(text)
                and not re.search(r"\b(?:private|приват\w*|личный эпизод)\b", text, re.I) for text in pair)
            and not user.lstrip().startswith("/") and not command.startswith("/")
            and not any(re.fullmatch(pattern, command, re.I | re.S) for pattern in _COMMANDS.values()))


def lexical_pairs(pairs, query, budget):
    """Stream the existing store, keeping only top matches and two recent pairs.

    Bounded RAM, linear scan fallback; exact strings and chronological whole pairs.
    """
    if budget <= 0:
        return []
    terms = {word[:4] for word in re.findall(r"[^\W_]{3,}", query.casefold())}
    best, recent = {}, {}
    for index, pair in enumerate(pairs):
        pair = tuple(pair)
        if not allowed_pair(pair):
            continue
        text = " ".join(pair).casefold()
        score = sum(term in text for term in terms)
        recent.pop(pair, None)
        recent[pair] = (index, score)
        if len(recent) > 2:
            recent.pop(next(iter(recent)))
        if score:
            best[pair] = (index, score)
            if len(best) > POLICY["history_pairs"]:
                del best[min(best, key=lambda p: (best[p][1], best[p][0]))]
    candidates = {**best, **recent}
    selected = []
    for pair in sorted(candidates, key=lambda p: (p in recent, candidates[p][1], candidates[p][0]), reverse=True):
        size = wire_size([{"role": role, "content": text} for role, text in zip(("user", "assistant"), pair)])
        if size <= budget and len(selected) < POLICY["history_pairs"]:
            selected.append(pair)
            budget -= size
    return sorted(selected, key=lambda p: candidates[p][0])


@dataclass(frozen=True)
class RetrievalConsent:
    history: bool = True
    facts: bool = True


@dataclass
class RetrievedContext:
    pairs: list
    facts: list[str]
    guidance: str


def retrieve(store, identity, query, *, consent, budget, pairs=(), private=False):
    """Query + trusted identity scope + consent + remaining wire budget -> context.

    Facts retain existing owner/guild/audience consent rules. Desktop history uses
    only the existing messages table. Discord disk pairs require separate exact
    scope transcript consent; callers supply only their accepted RAM scope.
    """
    facts, guidance = memory_context(store, identity, query, private=private, room=max(0, budget)) if consent.facts else ([], "")
    facts = list(dict.fromkeys(facts))
    budget -= wire_size([{"reference_facts": facts, "guidance": guidance}])
    if not consent.history or private:
        return RetrievedContext([], facts, guidance)
    if identity.source == "desktop":
        from itertools import chain
        pairs = chain(store.history_pairs(), pairs)
    else:
        from itertools import chain
        from nero_backend.discord_history import scope_for
        pairs = chain(store.discord_history_pairs(scope_for(identity)), pairs)
    selected = lexical_pairs(pairs, query, min(POLICY["history_chars"], max(0, budget)))
    return RetrievedContext(selected, facts, guidance)

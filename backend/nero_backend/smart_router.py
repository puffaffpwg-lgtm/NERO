"""Opt-in routing, entirely local. No prompts or routing events are persisted.

Deliberately closed vocabulary: unknown wording, commands and any prior turn
stay on the main model. This does not estimate complexity, quality or prices.
"""
import re

from nero_backend.ai_adapters import AdapterError


GREETINGS = frozenset({"привет", "здравствуй", "здравствуйте", "доброе утро",
    "добрый день", "добрый вечер", "hello", "hi", "good morning"})
QUESTIONS = frozenset({"сколько дней в неделе", "сколько месяцев в году",
    "сколько минут в часе", "сколько секунд в минуте",
    "how many days are in a week", "how many months are in a year"})


def classify(query, has_history=False):
    if has_history:
        return "main_context"
    if len(query) > 80:
        return "main_uncertain"
    # Strip only terminal punctuation; never remove embedded instructions.
    text = re.sub(r"\s+", " ", query.strip().casefold()).rstrip(".!?…")
    if text in GREETINGS:
        return "simple_greeting"
    if text in QUESTIONS:
        return "simple_fact"
    return "main_uncertain"


def fingerprint(resolved):
    if resolved is None:
        return None
    row, route = resolved
    return row["id"], row["revision"], route["route_version"]


def has_pairs(pairs):
    pairs = iter(pairs)
    try:
        return next(pairs, None) is not None
    finally:
        if hasattr(pairs, "close"):
            pairs.close()


def for_request(registry, query, has_history=False, force_main=False):
    with registry.connect() as db:
        route = db.execute("SELECT enabled,route_version FROM ai_task_routes WHERE task='simple_dialogue'").fetchone()
    # Provider deletion suspends a previously approved route; only an explicit
    # user disable (assign NULL, clearing route_version) returns to default-off.
    if route is None or not route["enabled"] and not route["route_version"]:
        return registry  # Default-off: the existing path is unchanged.
    if callable(has_history):
        has_history = has_history()
    return RequestRoute(registry, query, has_history, force_main)


class RequestRoute:
    """Request-local view; memory tasks still use their original registry route."""
    def __init__(self, registry, query, has_history, force_main):
        self.registry = registry
        self.query, self.has_history, self.force_main = query, has_history, force_main
        self.reason = "main_context" if force_main else classify(query, has_history)
        self.task = "simple_dialogue" if self.reason.startswith("simple_") else "dialogue"
        self.error = None
        self.resolved = None
        try:
            self.resolved = registry.resolve(self.task)
            if self.task == "simple_dialogue" and self.resolved is None:
                raise AdapterError("route_not_configured")
        except AdapterError as exc:
            self.error = exc
        self.expected = fingerprint(self.resolved)

    def __getattr__(self, name):
        return getattr(self.registry, name)

    def context_window(self, task="dialogue"):
        if task != "dialogue":
            return self.registry.context_window(task)
        return self.resolved[1].get("context_tokens") if self.resolved else None

    def chat(self, payload, task="dialogue", expected_route=None, source="desktop"):
        if task != "dialogue":
            return self.registry.chat(payload, task, expected_route, source)
        try:
            if self.error:
                raise self.error
            reason = "main_context" if self.force_main else classify(self.query, self.has_history)
            if reason != self.reason or fingerprint(self.registry.resolve(self.task)) != self.expected:
                raise AdapterError("configuration_changed")
            # A disabled/reassigned router also revokes a pending simple request.
            result = self.registry.chat(payload, self.task,
                expected_route=self.expected if self.expected is not None else ("legacy", None, None), source=source)
            if self.task == "simple_dialogue" and result.get("status") != "ok":
                raise AdapterError("smart_route_unavailable")
            return result
        except AdapterError as exc:
            if exc.code == "model_context_too_small":
                raise
            if self.task == "simple_dialogue":
                raise AdapterError("smart_route_unavailable") from None
            raise

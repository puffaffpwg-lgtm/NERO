"""Bounded, volatile accepted turns. No disk, retrieval API or activation logic."""
import json
import re
from collections import OrderedDict
from pathlib import Path

POLICY = json.loads((Path(__file__).resolve().parents[1] / "context_policy.json").read_text(encoding="utf-8"))


def select_pairs(pairs, query, budget=POLICY["history_chars"]):
    words = {word[:4] for word in re.findall(r"[^\W_]{3,}", query.casefold())}
    def rank(index):
        text = " ".join(pairs[index]).casefold()
        return (index >= len(pairs) - 2, sum(word in text for word in words), index)
    selected, used = [], 0
    for index in sorted(range(len(pairs)), key=rank, reverse=True):
        size = sum(map(len, pairs[index]))
        if used + size <= max(0, budget):
            selected.append(index)
            used += size
        if len(selected) == POLICY["history_pairs"]:
            break
    return [pairs[index] for index in sorted(selected)]


class RecentContext:
    def __init__(self):
        self.scopes = OrderedDict()

    def select(self, scope, query, budget=POLICY["history_chars"]):
        return select_pairs(self.scopes.get(scope, []), query, budget)

    def accept(self, scope, user, assistant):
        # Skip oversized turns rather than silently teaching partial statements.
        if (not user or not assistant or max(len(user), len(assistant)) > 8000
                or len(user) + len(assistant) > POLICY["history_chars"]):
            return
        pairs = self.scopes.pop(scope, [])
        pairs.append((user, assistant))
        while len(pairs) > POLICY["retained_pairs"] or sum(len(u) + len(a) for u, a in pairs) > POLICY["retained_chars"]:
            pairs.pop(0)
        self.scopes[scope] = pairs
        while len(self.scopes) > POLICY["scopes"]:
            self.scopes.popitem(last=False)

import policy from "../backend/context_policy.json" with { type: "json" };

export type ChatEntry = { role: "nero" | "user"; text: string };
export type ProviderMessage = { role: "system" | "user" | "assistant"; content: string };

/** Deterministic bounded context: recent turns first, then lexical relevance.
 * Entries come only from the current Desktop history; no new retrieval/store. */
export function buildChatPayload(history: ChatEntry[], personality: string): ProviderMessage[] {
  const latest = history[history.length - 1];
  if (!latest) return [{ role: "system", content: personality }];
  if (personality.length + latest.text.length > 32000) throw new Error("context_budget_exceeded");
  const groups: ChatEntry[][] = [];
  for (const entry of history.slice(0, -1)) {
    if (entry.role === "user") groups.push([entry]);
    else if (groups[groups.length - 1]?.length === 1) groups[groups.length - 1]!.push(entry);
  }
  const candidates = groups.filter(pair => pair.length === 2);
  const words = [...new Set((latest.text.toLowerCase().match(/[\p{L}\p{N}]{3,}/gu) ?? []).map(w => w.slice(0, 4)))];
  const ranked = candidates.map((pair, index) => ({ pair, index,
    recent: index >= candidates.length - 2 ? 1 : 0,
    score: words.filter(w => pair.some(e => e.text.toLowerCase().includes(w))).length,
  })).sort((a, b) => b.recent - a.recent || b.score - a.score || b.index - a.index);
  let budget = Math.min(policy.history_chars, 32000 - personality.length - latest.text.length);
  const selected: typeof ranked = [];
  for (const candidate of ranked) {
    const size = candidate.pair.reduce((sum, e) => sum + e.text.length, 0);
    if (size <= budget && selected.length < policy.history_pairs) {
      selected.push(candidate);
      budget -= size;
    }
  }
  return [{ role: "system", content: personality },
    ...[...selected.sort((a, b) => a.index - b.index).flatMap(c => c.pair), latest].map(item => ({
      role: item.role === "nero" ? "assistant" as const : "user" as const, content: item.text,
    }))];
}

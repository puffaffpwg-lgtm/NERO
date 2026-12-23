export type Presence = "idle" | "listening" | "thinking" | "speaking";

/** Desktop activity only. A running Discord process does not report live speech. */
export function presenceState(input: { desktop: boolean; discord: boolean; sending: boolean; speaking: boolean; micMode: string }): { kind: Presence; label: string } {
  if (!input.desktop || input.discord) return { kind: "idle", label: "Ожидание" };
  if (input.speaking) return { kind: "speaking", label: "Говорю" };
  if (input.sending) return { kind: "thinking", label: "Думаю" };
  if (input.micMode !== "idle") return { kind: "listening", label: "Слушаю" };
  return { kind: "idle", label: "Ожидание" };
}

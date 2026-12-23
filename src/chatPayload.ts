export type ChatEntry = { role: "nero" | "user"; text: string };
export type ProviderMessage = { role: "system" | "user" | "assistant"; content: string };

/** Keep the system instruction inside the Rust/FastAPI 20-message/32k limits. */
export function buildChatPayload(history: ChatEntry[], personality: string): ProviderMessage[] {
  const recent = history.slice(-19);
  while (recent.length > 1 &&
    recent.reduce((sum, item) => sum + item.text.length, personality.length) > 32000) {
    recent.shift();
  }
  return [
    { role: "system", content: personality },
    ...recent.map(item => ({
      role: item.role === "nero" ? "assistant" as const : "user" as const,
      content: item.text,
    })),
  ];
}

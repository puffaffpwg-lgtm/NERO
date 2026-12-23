export type MicVisualEvent = { kind: "level"; level: number } | { kind: "activation" };

/** Only a scalar loudness value is retained. No audio, text or network transport. */
export const micVisuals = {
  level: 0,
  listeners: new Set<(level: number) => void>(),
  set(level: number) {
    this.level = Number.isFinite(level) ? Math.min(1, Math.max(0, level)) : 0;
    for (const listener of this.listeners) {
      try { listener(this.level); } catch { /* One visual cannot break another. */ }
    }
  },
  subscribe(listener: (level: number) => void) {
    this.listeners.add(listener);
    listener(this.level);
    return () => { this.listeners.delete(listener); };
  },
};

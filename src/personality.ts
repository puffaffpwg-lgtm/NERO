import identity from "../backend/personality.json" with { type: "json" };

export const PERSONALITY_STORAGE_KEY = "nero.personality.style";

export type PersonalityStyle = "adaptive" | "direct" | "calm" | "toxic" | "max_toxic";

export const PERSONALITY_STYLES: Record<PersonalityStyle, string> = identity.styles;
export const NERO_PERSONALITY = identity.core;

export function personalityPrompt(style: PersonalityStyle): string {
  return `${NERO_PERSONALITY}\n${PERSONALITY_STYLES[style]}`;
}

export const DEFAULT_PERSONALITY_STYLE: PersonalityStyle = "adaptive";

export function isPersonalityStyle(value: string | null): value is PersonalityStyle {
  return value !== null && Object.prototype.hasOwnProperty.call(PERSONALITY_STYLES, value);
}

export function readPersonalityStyle(): PersonalityStyle {
  try {
    const value = localStorage.getItem(PERSONALITY_STORAGE_KEY);
    return isPersonalityStyle(value) ? value : DEFAULT_PERSONALITY_STYLE;
  } catch {
    return DEFAULT_PERSONALITY_STYLE;
  }
}

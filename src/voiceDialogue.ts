import rules from "../backend/voice_dialogue.json" with { type: "json" };

export type DialogueSettings = { enabled: boolean; timeout: number; speakerOnly: boolean; repeatCue: boolean };
const KEY = "nero.voice.dialogue";

export function readDialogueSettings(): DialogueSettings {
  let saved;
  try { saved = JSON.parse(localStorage.getItem(KEY) ?? "null"); } catch { /* use defaults */ }
  const timeout = Number.isInteger(saved?.timeout) && saved.timeout >= 5 && saved.timeout <= 60 ? saved.timeout : 15;
  return { enabled: saved?.enabled !== false, timeout, speakerOnly: saved?.speakerOnly !== false, repeatCue: saved?.repeatCue === true };
}

export function encodeDialogueSettings(settings = readDialogueSettings()): string {
  return [Number(settings.enabled), settings.timeout, Number(settings.speakerOnly), Number(settings.repeatCue)].join(",");
}

export function saveDialogueSettings(settings: DialogueSettings) {
  localStorage.setItem(KEY, JSON.stringify(settings));
  desktopDialogue.close();
}

function words(text: string) { return (text.toLowerCase().match(/[\p{L}\p{N}]+/gu) ?? []).join(" "); }
const farewellPattern = new RegExp(`^${rules.farewell}$`, "u");
const followupPattern = new RegExp(`^${rules.followup}`, "u");
const aside = new RegExp(rules.aside, "u");
export function isFarewell(text: string) { return farewellPattern.test(words(text)); }
export function isFollowup(text: string) {
  const normalized = words(text);
  const vocative = /^\s*(?:(?:а|ну|и)\s+)?[\p{L}\p{N}]+\s*,\s*[\p{L}\p{N}]/iu.test(text) && !/^\s*(?:да|нет|а|и|тогда|понятно)\s*,/iu.test(text);
  return !vocative && followupPattern.test(normalized) && !aside.test(normalized);
}

export class DesktopDialogue {
  private revision = 0;
  private opened = 0;
  private deadline = 0;
  close() { this.revision += 1; this.opened = this.deadline = 0; }
  begin() { this.close(); return this.revision; }
  available(captured: number, settings: DialogueSettings) {
    return settings.enabled && this.opened <= captured && captured < this.deadline;
  }
  complete(ticket: number, now: number, settings: DialogueSettings) {
    if (ticket === this.revision && settings.enabled) {
      this.opened = now;
      this.deadline = now + settings.timeout * 1000;
    }
  }
}

export const desktopDialogue = new DesktopDialogue();

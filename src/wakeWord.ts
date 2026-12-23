import wakeWords from "../backend/wake_words.json" with { type: "json" };

const names = new Set(wakeWords.names.map(name => name.toLowerCase()));
const leadIns = new Set(wakeWords.leadIns);
const greetings = new Set(wakeWords.greetings);
// Keep underscores and hyphenated compounds inside the token.
const token = /^[\p{L}\p{N}\p{Pc}]+(?:-[\p{L}\p{N}\p{Pc}]+)*/u;
const separators = /^(?:\p{White_Space}|(?!\p{Pc})\p{P})*/u;

function skipSeparators(text: string): string {
  return text.replace(separators, "");
}

/** Recognize an address at the start, optionally after one configured lead-in. */
export function commandAfterWake(text: string): string | null {
  let rest = skipSeparators(text);
  let word = token.exec(rest)?.[0];
  if (!word) return null;
  const lead = word.toLowerCase();
  if (leadIns.has(lead)) {
    const tail = rest.slice(word.length);
    rest = skipSeparators(tail);
    if (rest === tail) return null;
    word = token.exec(rest)?.[0];
  }
  if (!word || !names.has(word.toLowerCase())) return null;
  const tail = rest.slice(word.length);
  const command = skipSeparators(tail);
  if (tail && command === tail) return null;
  return command.trim() || (greetings.has(lead) ? lead : "");
}

/** Recognize an explicit stop request without matching ordinary conversation. */
export function isStopCommand(text: string): boolean {
  const command = commandAfterWake(text) ?? text;
  const normalized = command.replace(/^[\p{White_Space}\p{P}]+|[\p{White_Space}\p{P}]+$/gu, "");
  return normalized.toLowerCase() === "стоп";
}

export function cleanWakeCommand(text: string): string {
  return commandAfterWake(text) ?? text.trim();
}

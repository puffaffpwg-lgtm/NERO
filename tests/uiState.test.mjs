import assert from "node:assert/strict";
import { test } from "node:test";
import { presenceState } from "../src/uiState.ts";

const idle = { desktop: true, discord: false, sending: false, speaking: false, micMode: "idle" };
test("presence follows actual Desktop activity and playback takes priority", () => {
  assert.equal(presenceState(idle).label, "Ожидание");
  assert.equal(presenceState({ ...idle, micMode: "wake" }).label, "Слушаю");
  assert.equal(presenceState({ ...idle, micMode: "push" }).kind, "listening");
  assert.equal(presenceState({ ...idle, sending: true, micMode: "wake" }).label, "Думаю");
  assert.equal(presenceState({ ...idle, speaking: true, sending: true, micMode: "wake" }).label, "Говорю");
});
test("a Discord process or browser preview cannot imply live Discord speech", () => {
  assert.equal(presenceState({ ...idle, discord: true, speaking: true, sending: true, micMode: "wake" }).kind, "idle");
  assert.equal(presenceState({ ...idle, desktop: false, micMode: "wake" }).kind, "idle");
});

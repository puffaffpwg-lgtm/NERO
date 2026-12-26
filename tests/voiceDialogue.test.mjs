import assert from "node:assert/strict";
import { test } from "node:test";
import { DesktopDialogue, isFarewell, isFollowup, readDialogueSettings } from "../src/voiceDialogue.ts";

test("clean profile requires the name, explicit saved activation settings survive", () => {
  let saved = null;
  const previous = globalThis.localStorage;
  globalThis.localStorage = { getItem: () => saved };
  try {
    assert.equal(readDialogueSettings().enabled, false);
    saved = JSON.stringify({ enabled: true, timeout: 42, speakerOnly: false, repeatCue: true });
    assert.deepEqual(readDialogueSettings(), { enabled: true, timeout: 42, speakerOnly: false, repeatCue: true });
    saved = JSON.stringify({ enabled: false });
    assert.equal(readDialogueSettings().enabled, false);
  } finally { globalThis.localStorage = previous; }
});

test("Desktop opens after playback and stale playback cannot reopen after a mode change", () => {
  const d = new DesktopDialogue();
  const settings = { enabled: true, timeout: 15, speakerOnly: true, repeatCue: false };
  const first = d.begin();
  assert.equal(d.available(1000, settings), false);
  d.complete(first, 2000, settings);
  assert.equal(d.available(1999, settings), false);
  assert.equal(d.available(16999, settings), true);
  assert.equal(d.available(17000, settings), false);
  const second = d.begin();
  d.complete(second, 18000, settings);
  assert.equal(d.available(20000, settings), true);
  d.close();
  d.complete(second, 20000, settings);
  assert.equal(d.available(20001, settings), false);
});

test("follow-up filtering and whole-utterance farewell", () => {
  assert.ok(isFollowup("А что дальше?"));
  assert.ok(isFollowup("Да, расскажи подробнее"));
  assert.equal(isFollowup("А Саша, ты придёшь?"), false);
  assert.equal(isFollowup("Да, ребята, подождите"), false);
  assert.ok(isFarewell("Всё, спасибо!"));
  assert.ok(isFarewell("Закончили"));
  assert.equal(isFarewell("Пока что останься"), false);
});

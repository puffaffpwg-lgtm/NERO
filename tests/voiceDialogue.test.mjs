import assert from "node:assert/strict";
import { test } from "node:test";
import { DesktopDialogue, isFarewell, isFollowup } from "../src/voiceDialogue.ts";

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

import { test } from "node:test";
import assert from "node:assert/strict";
import { buildChatPayload } from "../src/chatPayload.ts";
import { NERO_PERSONALITY, PERSONALITY_STYLES, personalityPrompt } from "../src/personality.ts";
import identity from "../backend/personality.json" with { type: "json" };

test("system message counts toward the 20-message limit", () => {
  const history = Array.from({ length: 40 }, (_, i) => ({
    role: i % 2 ? "nero" : "user", text: `message-${i}`,
  }));
  const result = buildChatPayload(history, "NERO system");
  assert.ok(result.length <= 20);
  assert.equal(result[0].role, "system");
  assert.equal(result.at(-1).content, "message-39");
});

test("Desktop uses the canonical feminine identity for every saved style", () => {
  assert.equal(NERO_PERSONALITY, identity.core);
  for (const style of Object.keys(PERSONALITY_STYLES)) {
    assert.equal(personalityPrompt(style), `${identity.core}\n${identity.styles[style]}`);
    assert.match(personalityPrompt(style), /я поняла/);
  }
});

test("bounded selection retains a relevant earlier whole turn and the current request", () => {
  const history = [{ role: "user", text: "Проект маяк" }, { role: "nero", text: "Я поняла план маяка" }];
  for (let i = 0; i < 45; i++) history.push({ role: "user", text: `погода ${i}` }, { role: "nero", text: `ответ ${i}` });
  history.push({ role: "user", text: "Вернёмся к маяку" });
  const payload = buildChatPayload(history, personalityPrompt("calm"));
  assert.ok(payload.some(m => m.content === "Проект маяк"));
  assert.equal(payload.at(-1).content, "Вернёмся к маяку");
  assert.ok(payload.length <= 20);
  assert.throws(() => buildChatPayload([{role: "user", text: "x".repeat(32001)}], "NERO"), /budget/);
});

test("system plus history fit the backend budget", () => {
  const history = Array.from({ length: 25 }, (_, i) => ({
    role: i % 2 ? "nero" : "user", text: "x".repeat(7000),
  }));
  const payload = buildChatPayload(history, "y".repeat(2500));
  assert.ok(payload.length <= 20);
  assert.ok(payload.reduce((sum, item) => sum + item.content.length, 0) <= 32000);
  assert.equal(payload.at(-1).content, history.at(-1).text);
});

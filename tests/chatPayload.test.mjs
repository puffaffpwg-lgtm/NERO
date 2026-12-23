import { test } from "node:test";
import assert from "node:assert/strict";
import { buildChatPayload } from "../src/chatPayload.ts";

test("system message counts toward the 20-message limit", () => {
  const history = Array.from({ length: 40 }, (_, i) => ({
    role: i % 2 ? "nero" : "user", text: `message-${i}`,
  }));
  const result = buildChatPayload(history, "NERO system");
  assert.equal(result.length, 20);
  assert.equal(result[0].role, "system");
  assert.equal(result.at(-1).content, "message-39");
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

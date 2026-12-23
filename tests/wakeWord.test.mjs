import { test } from "node:test";
import assert from "node:assert/strict";
import { commandAfterWake, isStopCommand } from "../src/wakeWord.ts";
import cases from "./wakeWordCases.json" with { type: "json" };

for (const [transcript, expected] of cases) {
  test(`direct address: ${transcript}`, () => assert.equal(commandAfterWake(transcript), expected));
}

test("stop is an exact command, not a substring in an ordinary request", () => {
  assert.equal(isStopCommand("Неро, стоп!"), true);
  assert.equal(isStopCommand("Слушай, НЭРА: стоп!"), true);
  assert.equal(isStopCommand("стоп"), true);
  assert.equal(isStopCommand("Неро, стоп музыка"), false);
  assert.equal(isStopCommand("Неро, что такое стоп"), false);
});

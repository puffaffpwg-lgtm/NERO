import assert from "node:assert/strict";
import { test } from "node:test";
import { performWindowAction } from "../src/windowActions.ts";

function controls() {
  const calls = [];
  let maximized = false;
  return { calls, minimize: async () => { calls.push("minimize"); },
    toggleMaximize: async () => { calls.push("toggle"); maximized = !maximized; },
    isMaximized: async () => maximized, close: async () => { calls.push("close"); } };
}
test("window controls preserve maximize/restore state and use only their requested action", async () => {
  const window = controls();
  assert.equal(await performWindowAction(window, "maximize"), true);
  assert.equal(await performWindowAction(window, "maximize"), false);
  await performWindowAction(window, "minimize");
  await performWindowAction(window, "close");
  assert.deepEqual(window.calls, ["toggle", "toggle", "minimize", "close"]);
});
test("a denied window action does not fall back to another action", async () => {
  const window = controls();
  window.toggleMaximize = async () => { throw Error("denied"); };
  await assert.rejects(performWindowAction(window, "maximize"), /denied/);
  await assert.rejects(performWindowAction(window, "shell"), /unsupported/);
  assert.deepEqual(window.calls, []);
});

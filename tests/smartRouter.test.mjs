import assert from "node:assert/strict";
import { test } from "node:test";
import { routingReason, simpleRouteReady, legacyMigration, cacheSpeechRoute, registryAction } from "../src/providerRegistry.ts";

test("router enable needs a model, chat protocol and bound cloud key", () => {
  const profile = { base_url: "https://cheap.example/v1", chat_protocol: "responses", credential_bound: false };
  assert.equal(simpleRouteReady(undefined, "m"), false);
  assert.equal(simpleRouteReady(profile, "m"), false);
  assert.equal(simpleRouteReady({ ...profile, credential_bound: true }, "m"), true);
  assert.equal(simpleRouteReady({ ...profile, credential_bound: true }, " "), false);
  assert.equal(simpleRouteReady({ ...profile, chat_protocol: null, credential_bound: true }, "m"), false);
  assert.equal(simpleRouteReady({ ...profile, base_url: "http://127.0.0.1:8000/v1" }, "m"), true);
  assert.equal(simpleRouteReady({ ...profile, base_url: "https://localhost.evil.example/v1" }, "m"), false);
});

test("reason display is finite and never echoes provider or user input", () => {
  for (const reason of ["simple_greeting", "simple_fact", "main_context", "main_uncertain"]) assert.ok(routingReason(reason));
  assert.equal(routingReason(), "");
  assert.equal(routingReason("user secret"), "");
});

test("legacy migration and route caches do not opt in or switch primary and speech", () => {
  const values = new Map([["nero.provider", "ollama"], ["nero.ollama.model", "old-model"], ["nero.voice.provider", "resellapi"]]);
  const storage = { getItem: k => values.get(k) ?? null, setItem: (k, v) => values.set(k, v) };
  assert.equal(legacyMigration(storage).provider, "ollama");
  assert.equal(legacyMigration(storage).simple_dialogue, undefined);
  cacheSpeechRoute({ providers: [], routes: [{ task: "simple_dialogue", enabled: 1, provider_id: "cheap", model_id: "m" }] }, storage);
  assert.equal(values.get("nero.ai.dialogue.route.v1"), undefined);
  assert.equal(values.get("nero.ai.speech.route.v1"), undefined);
  assert.equal(values.get("nero.voice.provider"), "resellapi");
  assert.equal(values.get("nero.ollama.model"), "old-model");
});

test("Desktop registry action sends one explicit router assignment via existing IPC", async () => {
  const previousWindow = globalThis.window;
  const previousStorage = globalThis.localStorage;
  const calls = [];
  globalThis.window = { __TAURI_INTERNALS__: { invoke: async (command, args) => {
    calls.push({ command, args });
    return { status: "ok", state: { providers: [], routes: [{ task: "simple_dialogue", enabled: 1 }] } };
  } } };
  globalThis.localStorage = { setItem() { throw new Error("must not change primary/speech/legacy caches"); } };
  try {
    const action = { op: "assign", task: "simple_dialogue", provider_id: "existing", revision: 3,
      model_id: "small", context_tokens: 12000, confirmed: true };
    assert.equal((await registryAction(action)).status, "ok");
    assert.deepEqual(calls, [{ command: "ai_manage", args: { action } }]);
  } finally {
    globalThis.window = previousWindow;
    globalThis.localStorage = previousStorage;
  }
});

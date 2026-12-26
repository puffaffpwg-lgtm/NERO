import assert from "node:assert/strict";
import { test } from "node:test";
import { legacyMigration, cacheSpeechRoute, routeProfile, contextWindow } from "../src/providerRegistry.ts";

function storage(initial = {}) {
  const values = new Map(Object.entries(initial));
  return { values, getItem: key => values.get(key) ?? null, setItem: (key, value) => values.set(key, value) };
}
test("fresh migration contains no author provider, accounts, voice/model IDs or credentials", () => {
  const local = storage();
  assert.ok(Object.values(legacyMigration(local)).every(value => value === ""));
  assert.equal(local.values.size, 0);
});
test("migration preserves existing user configuration and excludes arbitrary localStorage secrets", () => {
  const local = storage({ "nero.provider": "starimg", "nero.starimg.model": "existing-model", "nero.voice.provider": "elevenlabs",
    "nero.elevenlabs.voice_id": "user-voice", "nero.elevenlabs.model_id": "user-tts-model", "unrelated.api_key": "never-include" });
  const migrated = legacyMigration(local);
  assert.equal(migrated.starimg_model, "existing-model"); assert.equal(migrated.eleven_voice, "user-voice");
  assert.ok(!JSON.stringify(migrated).includes("never-include")); assert.equal(local.values.get("unrelated.api_key"), "never-include");
});
test("the older implicit local voice is preserved only when it was enabled", () => {
  assert.equal(legacyMigration(storage({ "nero.voice.enabled": "1" })).speech_provider, "qwen");
  assert.equal(legacyMigration(storage()).speech_provider, "");
});
test("independent routes can share one provider and credential identity", () => {
  const profile = { id: "same-provider", revision: 1, name: "Gateway", base_url: "https://gateway.example/v1" };
  const snapshot = { providers: [profile], routes: [
    { task: "dialogue", provider_id: profile.id, enabled: 1, model_id: "chat-model" },
    { task: "speech", provider_id: profile.id, enabled: 1, model_id: "speech-model", voice_id: "voice", route_version: "version" },
  ] };
  assert.equal(routeProfile(snapshot, "dialogue").profile, routeProfile(snapshot, "speech").profile);
  const local = storage(); cacheSpeechRoute(snapshot, local);
  const speech = JSON.parse(local.getItem("nero.ai.speech.route.v1"));
  assert.equal(speech.name, "Gateway"); assert.equal(speech.local, false); assert.equal(speech.routeToken, "1_version");
  assert.equal(JSON.parse(local.getItem("nero.ai.dialogue.route.v1")).enabled, true);
});
test("no route leaves legacy settings alone; explicit disable is cached without fallback", () => {
  const local = storage({ "nero.voice.provider": "resellapi" });
  cacheSpeechRoute({ providers: [], routes: [] }, local);
  assert.equal(local.getItem("nero.ai.speech.route.v1"), null);
  cacheSpeechRoute({ providers: [], routes: [{ task: "speech", provider_id: null, enabled: 0 }] }, local);
  assert.equal(JSON.parse(local.getItem("nero.ai.speech.route.v1")).enabled, false);
  assert.equal(local.getItem("nero.voice.provider"), "resellapi");
});
test("loopback is labelled local but similar-looking public hosts are cloud", () => {
  for (const [base, expected] of [["http://127.0.0.1:8080/v1", true], ["http://localhost/v1", true], ["https://localhost.evil.example/v1", false]]) {
    const local = storage();
    cacheSpeechRoute({ providers: [{ id: "p", name: "test", revision: 1, base_url: base }], routes: [{ task: "speech", provider_id: "p", enabled: 1 }] }, local);
    assert.equal(JSON.parse(local.getItem("nero.ai.speech.route.v1")).local, expected);
  }
});


test("context window is optional, bounded and never inferred from model IDs", () => {
  assert.equal(contextWindow(""), null);
  assert.equal(contextWindow("7500"), 7500);
  assert.equal(contextWindow("10000000"), 10000000);
  for (const value of ["0", "1024", "10000001", "1.5", "NaN", "model-128k"]) assert.throws(() => contextWindow(value));
});

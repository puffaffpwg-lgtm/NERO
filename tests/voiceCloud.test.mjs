import { test } from "node:test";
import assert from "node:assert/strict";
import {
  DEFAULT_ELEVENLABS_MODEL_ID,
  DEFAULT_ELEVENLABS_VOICE_ID,
  splitCloudSpeech,
  readElevenLabsSettings,
  readSpeechProvider,
  readManagedSpeech,
} from "../src/voice.ts";

test("fresh public voice configuration has no personal IDs or implicit cloud route", t => {
  assert.equal(DEFAULT_ELEVENLABS_VOICE_ID, "");
  assert.equal(DEFAULT_ELEVENLABS_MODEL_ID, "");
  const previous = globalThis.localStorage;
  const values = new Map();
  globalThis.localStorage = { getItem: key => values.get(key) ?? null };
  t.after(() => { globalThis.localStorage = previous; });
  assert.deepEqual(readElevenLabsSettings(), { voiceId: "", modelId: "" });
  assert.equal(readSpeechProvider(), "none");
  values.set("nero.elevenlabs.voice_id", "explicit-user-voice");
  values.set("nero.elevenlabs.model_id", "explicit-user-model");
  values.set("nero.voice.provider", "elevenlabs");
  assert.deepEqual(readElevenLabsSettings(), { voiceId: "explicit-user-voice", modelId: "explicit-user-model" });
  assert.equal(readSpeechProvider(), "elevenlabs");
});

test("an explicitly disabled managed voice never revives a legacy provider", t => {
  const previous = globalThis.localStorage;
  const values = new Map([["nero.voice.provider", "resellapi"], ["nero.ai.speech.route.v1", JSON.stringify({ enabled: false })]]);
  globalThis.localStorage = { getItem: key => values.get(key) ?? null };
  t.after(() => { globalThis.localStorage = previous; });
  assert.equal(readSpeechProvider(), "none");
  values.set("nero.ai.speech.route.v1", JSON.stringify({ enabled: true, id: "profile", name: "My TTS", local: false }));
  assert.equal(readSpeechProvider(), "configured");
  assert.equal(readManagedSpeech().id, "profile");
});

test("finished sentences are grouped rather than billed token by token", () => {
  const phrases = splitCloudSpeech("Привет! Я Неро. " + "Больше текста. ".repeat(80));
  assert.ok(phrases.length > 1 && phrases.length <= 5);
  assert.ok(phrases.every(phrase => phrase.length <= 600));
  assert.match(phrases[0], /Привет!/);
});

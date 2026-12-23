import assert from "node:assert/strict";
import { test } from "node:test";
import { activationVolume, DesktopAudioQueue, playActivationSound, readActivationSettings, saveActivationSettings } from "../src/activationSound.ts";

test("acknowledgements wait for current speech and do not replace queued audio", async () => {
  const queue = new DesktopAudioQueue();
  const order = [];
  const current = Promise.withResolvers();
  const speech = queue.enqueue(async () => { order.push("speech start"); await current.promise; order.push("speech done"); });
  const cue = queue.enqueue(async () => { order.push("cue"); });
  const reply = queue.enqueue(async () => { order.push("next reply"); });
  await Promise.resolve();
  assert.deepEqual(order, ["speech start"]);
  assert.equal(queue.busy, true);
  current.resolve();
  await Promise.all([speech, cue, reply]);
  assert.deepEqual(order, ["speech start", "speech done", "cue", "next reply"]);
  assert.equal(queue.busy, false);
});

test("the audio asset plays locally with volume and temporarily guards capture", async (t) => {
  const oldAudio = globalThis.Audio;
  let audio;
  globalThis.Audio = class {
    constructor(url) { this.url = url; audio = this; }
    async play() { this.playing = true; }
    pause() { this.playing = false; }
  };
  t.after(() => { globalThis.Audio = oldAudio; });
  const guard = [];
  await playActivationSound(0, () => assert.fail("muted cue touched capture"));
  assert.equal(audio, undefined);
  const play = playActivationSound(35, value => guard.push(value));
  assert.match(audio.url, /backend\/assets\/nero-activation\.wav$/);
  assert.equal(audio.volume, 0.35);
  assert.equal(audio.playing, true);
  assert.deepEqual(guard, [true]);
  audio.onended();
  await play;
  assert.equal(audio.playing, false);
  assert.deepEqual(guard, [true, false]);
});

test("activation sound is enabled by default and remembers volume when switched off", (t) => {
  const descriptor = Object.getOwnPropertyDescriptor(globalThis, "localStorage");
  const settings = new Map();
  Object.defineProperty(globalThis, "localStorage", { configurable: true, value: {
    getItem: key => settings.get(key) ?? null,
    setItem: (key, value) => settings.set(key, value),
  } });
  t.after(() => {
    if (descriptor) Object.defineProperty(globalThis, "localStorage", descriptor);
    else delete globalThis.localStorage;
  });
  assert.deepEqual(readActivationSettings(), { enabled: true, volume: 35 });
  saveActivationSettings({ enabled: false, volume: 60 });
  assert.equal(activationVolume(), 0);
  saveActivationSettings({ ...readActivationSettings(), enabled: true });
  assert.equal(activationVolume(), 60);
});

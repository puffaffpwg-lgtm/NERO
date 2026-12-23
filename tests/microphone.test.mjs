import assert from "node:assert/strict";
import { test } from "node:test";
import { Microphone } from "../src/microphone.ts";

test("switching away from Desktop releases a microphone granted after the switch", async (t) => {
  let grant;
  let tracksStopped = 0;
  class Recorder {
    state = "inactive";
    start() { this.state = "recording"; }
    stop() { this.state = "inactive"; }
    static isTypeSupported() { return true; }
  }
  const track = { enabled: true, stop: () => { tracksStopped += 1; } };
  const stream = { getTracks: () => [track], getAudioTracks: () => [track] };
  const oldMediaDevices = Object.getOwnPropertyDescriptor(navigator, "mediaDevices");
  Object.defineProperty(navigator, "mediaDevices", {
    configurable: true,
    value: { getUserMedia: () => new Promise(resolve => { grant = resolve; }) },
  });
  const oldWindow = globalThis.window;
  const oldRecorder = globalThis.MediaRecorder;
  globalThis.window = { MediaRecorder: Recorder };
  globalThis.MediaRecorder = Recorder;
  t.after(() => {
    if (oldMediaDevices) Object.defineProperty(navigator, "mediaDevices", oldMediaDevices);
    else delete navigator.mediaDevices;
    globalThis.window = oldWindow;
    globalThis.MediaRecorder = oldRecorder;
  });

  const microphone = new Microphone(() => assert.fail("stale microphone recorded"), () => {}, () => {});
  t.after(() => microphone.stop());
  const pending = microphone.start("wake");
  microphone.stop();
  grant(stream);
  await pending;
  assert.equal(microphone.mode, "idle");
  assert.equal(tracksStopped, 1);

  microphone.setActivationSoundPlaying(true);
  const restored = microphone.start("wake");
  grant(stream);
  await restored;
  assert.equal(microphone.mode, "wake");
  assert.equal(track.enabled, false);
  microphone.setActivationSoundPlaying(false);
  assert.equal(track.enabled, true);
  microphone.stop();
  assert.equal(tracksStopped, 2);
});

test("activation visuals follow the existing wake decision, including name-only arming", async () => {
  const visual = [], accepted = [];
  const microphone = new Microphone((text, wake) => accepted.push({ text, wake }), () => {}, () => {}, undefined,
    event => visual.push(event));
  microphone.mode = "wake";
  let transcript = "Вчера мы обсуждали Неро";
  microphone.transcribe = async () => transcript;
  async function segment() {
    microphone.wakePending = { blob: new Blob([]), captured: 0 };
    await microphone.processWake(microphone.sequence);
  }
  await segment();
  assert.deepEqual(visual, []);
  transcript = "Неро"; await segment();
  assert.deepEqual(visual, [{ kind: "activation" }]);
  assert.deepEqual(accepted, []);
  transcript = "как дела"; await segment();
  assert.deepEqual(accepted, [{ text: "как дела", wake: true }]);
  microphone.stop();
  assert.deepEqual(visual.at(-1), { kind: "level", level: 0 });
});

test("a failing visual observer cannot discard a valid spoken request", async () => {
  const accepted = [];
  const microphone = new Microphone(text => accepted.push(text), () => {}, () => {}, undefined,
    () => { throw Error("visual failure"); });
  microphone.mode = "wake";
  microphone.transcribe = async () => "Неро, привет";
  microphone.wakePending = { blob: new Blob([]), captured: 0 };
  await microphone.processWake(microphone.sequence);
  assert.deepEqual(accepted, ["привет"]);
  assert.doesNotThrow(() => microphone.stop());
});

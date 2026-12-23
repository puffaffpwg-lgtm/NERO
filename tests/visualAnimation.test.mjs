import assert from "node:assert/strict";
import { test } from "node:test";
import { normalizedLoudness, startInputMeter } from "../src/audioMeter.ts";
import { revealCount, projectParticle } from "../src/animationMath.ts";
import { micVisuals } from "../src/visualSignals.ts";

test("waveform uses measured loudness with a quiet floor and bounded loud input", () => {
  assert.equal(normalizedLoudness(new Float32Array(512)), 0);
  assert.equal(normalizedLoudness(new Float32Array([NaN])), 0);
  assert.equal(normalizedLoudness(new Float32Array([1, -1])), 1);
  const quiet = normalizedLoudness(new Float32Array([.02, -.02]));
  const loud = normalizedLoudness(new Float32Array([.1, -.1]));
  assert.ok(quiet > 0 && loud > quiet && loud < 1);
});

test("meter reuses the supplied stream, never routes to speakers, and releases only its own nodes", t => {
  const oldInterval = globalThis.setInterval, oldClear = globalThis.clearInterval;
  let tick, closed = 0, disconnected = 0, cleared = 0;
  globalThis.setInterval = fn => { tick = fn; return 42; };
  globalThis.clearInterval = id => { assert.equal(id, 42); cleared++; };
  t.after(() => { globalThis.setInterval = oldInterval; globalThis.clearInterval = oldClear; });
  const stream = { getTracks: () => assert.fail("meter must not stop microphone tracks") };
  const analyser = { fftSize: 0, disconnect: () => disconnected++, getFloatTimeDomainData: data => data.fill(.1) };
  const source = { connect: target => assert.equal(target, analyser), disconnect: () => disconnected++ };
  const levels = [];
  const stop = startInputMeter(stream, value => levels.push(value), () => ({ state: "running",
    createMediaStreamSource: input => { assert.equal(input, stream); return source; },
    createAnalyser: () => analyser, close: async () => { closed++; } }));
  tick(); assert.ok(levels[0] > 0);
  stop(); stop();
  assert.equal(levels.at(-1), 0);
  assert.equal(closed, 1); assert.equal(cleared, 1); assert.equal(disconnected, 2);
});

test("a missing audio analyser is a harmless visual failure", () => {
  const levels = [];
  const stop = startInputMeter({}, level => levels.push(level), () => { throw Error("unsupported"); });
  assert.deepEqual(levels, [0]);
  assert.doesNotThrow(stop);
});

test("typing ends promptly, never exposes half a surrogate pair, and reduced motion shows all text", () => {
  const points = Array.from("Привет 🌙");
  assert.equal(revealCount(points.length, 0), 0);
  assert.equal(revealCount(points.length, 2000), points.length);
  assert.equal(revealCount(points.length, 0, true), points.length);
  assert.equal(points.slice(0, revealCount(points.length, 2000)).join(""), "Привет 🌙");
});

test("3D rotation changes depth and perspective without unbounded coordinates", () => {
  const point = { x: 120, y: 30, z: 100 };
  const start = projectParticle(point, 0), later = projectParticle(point, 5);
  assert.notEqual(start.depth, later.depth);
  for (const time of [0, 5, 100, 10000]) {
    const p = projectParticle(point, time);
    assert.ok(p.x > 0 && p.x < 520 && p.y > 0 && p.y < 520 && Number.isFinite(p.scale));
  }
});

test("visual scalar bus clamps invalid levels, resets silence, and unsubscribes", () => {
  const values = [];
  const unsubscribe = micVisuals.subscribe(level => values.push(level));
  micVisuals.set(4); micVisuals.set(NaN); unsubscribe(); micVisuals.set(.5);
  assert.deepEqual(values, [0, 1, 0]);
  micVisuals.set(0);
});

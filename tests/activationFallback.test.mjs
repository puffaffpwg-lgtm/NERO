import assert from "node:assert/strict";
import { test } from "node:test";
import { mkdtempSync, readFileSync, rmSync, rmdirSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { activationWave, ensureActivationSound } from "../scripts/ensure-activation-sound.mjs";

test("missing activation asset has reproducible stereo PCM16 fallback", t => {
  const directory = mkdtempSync(join(tmpdir(), "nero-cue-"));
  const path = join(directory, "cue.wav");
  t.after(() => { rmSync(path, { force: true }); rmdirSync(directory); });
  assert.equal(ensureActivationSound(path), true);
  const wave = readFileSync(path);
  assert.deepEqual(wave, activationWave());
  assert.equal(wave.readUInt32LE(24), 48000);
  assert.equal(wave.readUInt16LE(22), 2);
  assert.equal(wave.readUInt16LE(34), 16);
  assert.equal(wave.readUInt32LE(40), 11520 * 4);
  assert.equal(wave.readInt16LE(44), 0);
  assert.equal(wave.readInt16LE(wave.length - 2), 0);
  assert.equal(ensureActivationSound(path), false);
});

test("existing preferred sound is preserved byte for byte", t => {
  const directory = mkdtempSync(join(tmpdir(), "nero-cue-"));
  const path = join(directory, "cue.wav");
  t.after(() => { rmSync(path, { force: true }); rmdirSync(directory); });
  writeFileSync(path, "preferred local data");
  assert.equal(ensureActivationSound(path), false);
  assert.equal(readFileSync(path, "utf8"), "preferred local data");
});

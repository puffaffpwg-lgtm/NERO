/** Original deterministic fallback. An existing local asset always takes priority. */
import { mkdirSync, writeFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

export function activationWave() {
  const rate = 48000;
  const frames = 11520; // 240 ms, stereo PCM16.
  const wave = Buffer.alloc(44 + frames * 4);
  wave.write("RIFF", 0);
  wave.writeUInt32LE(wave.length - 8, 4);
  wave.write("WAVEfmt ", 8);
  wave.writeUInt32LE(16, 16);
  wave.writeUInt16LE(1, 20);
  wave.writeUInt16LE(2, 22);
  wave.writeUInt32LE(rate, 24);
  wave.writeUInt32LE(rate * 4, 28);
  wave.writeUInt16LE(4, 32);
  wave.writeUInt16LE(16, 34);
  wave.write("data", 36);
  wave.writeUInt32LE(frames * 4, 40);
  for (let frame = 0; frame < frames; frame++) {
    const envelope = Math.sin(Math.PI * frame / (frames - 1)) ** 2;
    const sample = Math.round(0.18 * 32767 * envelope * Math.sin(2 * Math.PI * 540 * frame / rate));
    wave.writeInt16LE(sample, 44 + frame * 4);
    wave.writeInt16LE(sample, 46 + frame * 4);
  }
  return wave;
}

export function ensureActivationSound(path) {
  mkdirSync(dirname(path), { recursive: true });
  try {
    writeFileSync(path, activationWave(), { flag: "wx" });
    return true;
  } catch (error) {
    if (error.code === "EEXIST") return false;
    throw error;
  }
}

export function activationDataUrl() {
  return `data:audio/wav;base64,${activationWave().toString("base64")}`;
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const path = fileURLToPath(new URL("../backend/assets/nero-activation.wav", import.meta.url));
  if (ensureActivationSound(path)) console.log("Generated local activation fallback (240 ms).");
}

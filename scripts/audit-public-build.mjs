import { readdir, readFile } from "node:fs/promises";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { activationWave } from "./ensure-activation-sound.mjs";

const root = fileURLToPath(new URL("../dist-public/", import.meta.url));
let files = 0, signals = 0;
async function inspect(directory) {
  for (const entry of await readdir(directory, { withFileTypes: true })) {
    const path = join(directory, entry.name);
    if (entry.isSymbolicLink()) throw Error("public_build_symlink_rejected");
    if (entry.isDirectory()) { await inspect(path); continue; }
    if (!/\.(?:html|css|js|svg|png|ico)$/.test(entry.name)) throw Error("unexpected_public_artifact_type");
    const data = await readFile(path);
    files++;
    if (!/\.(?:html|css|js|svg)$/.test(entry.name)) continue;
    const text = data.toString("utf8");
    if (/-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----|\bsk-[A-Za-z0-9_-]{20,}|\bresell_api_[A-Za-z0-9]{16,}/.test(text)) throw Error("known_secret_pattern_in_public_build");
    for (const match of text.matchAll(/data:audio\/wav;base64,([A-Za-z0-9+/=]+)/g)) {
      if (!Buffer.from(match[1], "base64").equals(activationWave())) throw Error("unrecognized_public_audio");
      signals++;
    }
  }
}
await inspect(root);
if (signals !== 1) throw Error("public_system_sound_not_verified");
console.log(`Public UI audit passed: ${files} files; original deterministic system cue; no database, cache, model, log or standalone audio artifacts.`);

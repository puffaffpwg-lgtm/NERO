/** Public UI build: never replaces the owner's local sound/configuration. */
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";

const root = fileURLToPath(new URL("../", import.meta.url));
const env = Object.fromEntries(Object.entries(process.env).filter(([name]) => !name.startsWith("VITE_")));
env.NERO_PUBLIC_BUILD = "1";
for (const entry of ["../node_modules/typescript/bin/tsc", "../node_modules/vite/bin/vite.js"]) {
  const args = [fileURLToPath(new URL(entry, import.meta.url))];
  if (entry.includes("vite")) args.push("build");
  const result = spawnSync(process.execPath, args, { cwd: root, env, stdio: "inherit", shell: false });
  if (result.status !== 0) process.exit(result.status ?? 1);
}
const audit = spawnSync(process.execPath, [fileURLToPath(new URL("audit-public-build.mjs", import.meta.url))], { cwd: root, env, stdio: "inherit", shell: false });
process.exitCode = audit.status ?? 1;

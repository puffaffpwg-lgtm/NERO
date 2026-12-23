import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import { activationDataUrl } from "./scripts/ensure-activation-sound.mjs";
// @ts-expect-error type error without @types/node package
import process from "node:process";
const host = process.env.TAURI_DEV_HOST;
const publicBuild = process.env.NERO_PUBLIC_BUILD === "1";

// https://vite.dev/config/
export default defineConfig(() => ({
  plugins: [
    ...(publicBuild ? [{
      name: "nero-public-system-sound",
      enforce: "pre" as const,
      transform(code: string, id: string) {
        if (!id.replaceAll("\\", "/").endsWith("/src/activationSound.ts")) return;
        const expression = 'new URL("../backend/assets/nero-activation.wav", import.meta.url).href';
        if (!code.includes(expression)) throw new Error("public_activation_sound_transform_missing");
        return { code: code.replace(expression, JSON.stringify(activationDataUrl())), map: null };
      },
    }] : []),
    react(),
  ],
  envPrefix: publicBuild ? [] : "VITE_",
  build: publicBuild ? { outDir: "dist-public" } : undefined,

  // Vite options tailored for Tauri development and only applied in `tauri dev` or `tauri build`
  //
  // 1. prevent Vite from obscuring rust errors
  clearScreen: false,
  // 2. tauri expects a fixed port, fail if that port is not available
  server: {
    port: 1420,
    strictPort: true,
    host: host || "127.0.0.1",
    hmr: host
      ? {
          protocol: "ws",
          host,
          port: 1421,
        }
      : undefined,
    watch: {
      // 3. tell Vite to ignore watching `src-tauri`
      ignored: ["**/src-tauri/**"],
    },
  },
}));

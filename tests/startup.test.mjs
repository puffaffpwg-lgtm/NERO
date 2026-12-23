import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import vm from "node:vm";
import { test } from "node:test";
import ts from "typescript";
import React from "react";
import { renderToString } from "react-dom/server";

const require = createRequire(import.meta.url);
function startup() {
  const module = { exports: {} };
  const code = ts.transpileModule(readFileSync(new URL("../src/Startup.tsx", import.meta.url), "utf8"), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX, target: ts.ScriptTarget.ES2022 },
  }).outputText;
  vm.runInNewContext(code, { exports: module.exports, module, require: name => {
    if (name === "@tauri-apps/api/core") return { isTauri: () => true, invoke: () => assert.fail("Rendering must not start native processes or network") };
    if (name === "./WindowTitlebar") return { __esModule: true, default: () => React.createElement("header", null, "NERO") };
    if (name.endsWith(".css")) return {};
    return require(name);
  }, performance, setTimeout, clearTimeout });
  return module.exports;
}
test("the first React frame is an honest local readiness screen with no model or network calls", () => {
  const { default: Startup } = startup();
  const html = renderToString(React.createElement(Startup));
  assert.match(html, /Подключение локального backend/);
  assert.match(html, /AI-модели и облачные запросы не запускаются/);
  assert.doesNotMatch(html, /32%|Подключён|API-ключ/);
});
test("a failed lazy import has a retry screen instead of an empty window", () => {
  const { StartupErrorBoundary } = startup();
  const boundary = new StartupErrorBoundary({ children: "main" });
  boundary.state = { failed: true };
  const html = renderToString(boundary.render());
  assert.match(html, /Интерфейс не загрузился/);
  assert.match(html, /Повторить загрузку/);
});

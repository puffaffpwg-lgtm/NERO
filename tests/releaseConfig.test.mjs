import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import {test} from "node:test";
const config=JSON.parse(readFileSync(new URL("../src-tauri/tauri.conf.json",import.meta.url),"utf8"));
test("production WebView denies remote scripts, arbitrary network and embedded objects",()=>{
  const csp=config.app.security.csp;
  assert.equal(csp["default-src"],"'self'");
  assert.equal(csp["script-src"],"'self'");
  assert.equal(csp["object-src"],"'none'");
  assert.equal(csp["style-src"],"'self'");
  assert.equal(csp["style-src-attr"],"'unsafe-inline'");
  assert.deepEqual(csp["connect-src"].split(" "),["'self'","ipc:","http://ipc.localhost","https://ipc.localhost"]);
  assert.ok(!readFileSync(new URL("../index.html",import.meta.url),"utf8").includes('onclick='));
});
test("installer is current-user NSIS with explicit WebView bootstrap and fixed runtimes",()=>{
  assert.deepEqual(config.bundle.targets,["nsis"]);
  assert.equal(config.bundle.windows.nsis.installMode,"currentUser");
  assert.equal(config.bundle.windows.webviewInstallMode.type,"downloadBootstrapper");
  assert.deepEqual(config.bundle.resources,{"runtime/":"runtime/"});
});

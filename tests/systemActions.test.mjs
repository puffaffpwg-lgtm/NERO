import assert from "node:assert/strict";
import { test } from "node:test";
import { changeActionPermissions } from "../src/systemActions.ts";

const off = { enabled: false, launch: false, activate: false, volume: false, registered_apps: [] };

test("declining Desktop permission expansion never invokes backend", async () => {
  let saved = false;
  assert.equal(await changeActionPermissions(off, { ...off, enabled: true }, () => false,
    async () => { saved = true; }), null);
  assert.equal(saved, false);
});

test("registering an application requires an explicit confirmation", async () => {
  let payload;
  await changeActionPermissions(off, { ...off, registered_apps: ["notepad"] }, () => true,
    async value => { payload = value; return { status: "ok" }; });
  assert.deepEqual(payload, { permissions: { ...off, registered_apps: ["notepad"] }, confirmed: true });
});

test("revocation is immediate and does not ask to confirm", async () => {
  let payload;
  await changeActionPermissions({ ...off, enabled: true, launch: true, registered_apps: ["notepad"] }, off,
    () => { throw Error("Revocation must not be delayed"); }, async value => { payload = value; return { status: "ok" }; });
  assert.deepEqual(payload, { permissions: off, confirmed: false });
});

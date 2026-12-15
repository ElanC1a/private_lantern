// node --test scripts/test-bundle-name.mjs: an imported zip that was never named ("scan-<id>.zip",
// as the backend calls a download without a name) gets no name in My scans (api/scans.js
// bundleScanName), for ids of either length: 32 hex characters (uuid4, before 9 Dec 2026) and 64
// (the backend's new_id since). The module is loaded through Vite (it reads import.meta.env).
import assert from "node:assert/strict";
import { after, before, test } from "node:test";
import { fileURLToPath } from "node:url";
import { createServer } from "vite";

globalThis.localStorage = { getItem: () => null, setItem: () => {}, removeItem: () => {} };
globalThis.window = { location: { hostname: "localhost", origin: "http://localhost:3000" } };
globalThis.addEventListener ??= () => {}; // api/trash.js listens for pagehide

const OLD_ID = "395339c475e6425182becc507019f98b";
const NEW_ID = "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08";

let server, bundleScanName;
before(async () => {
  server = await createServer({ root: fileURLToPath(new URL("..", import.meta.url)), configFile: false, logLevel: "silent", server: { middlewareMode: true, hmr: false }, appType: "custom" });
  ({ bundleScanName } = await server.ssrLoadModule("/src/api/scans.js"));
});
after(() => server?.close());

test("a zip named after its id, old or new, gets no name", () => {
  for (const id of [OLD_ID, NEW_ID]) {
    assert.equal(bundleScanName(undefined, `scan-${id}.zip`), null, id);
    assert.equal(bundleScanName(undefined, `scan-${id} 2026-12-09 (1).zip`), null, id); // as a browser saves it twice
    assert.equal(bundleScanName(`scan-${id}`, "whatever.zip"), null, id);
  }
});

test("anything else named like an id keeps its name", () => {
  for (const name of [`scan-${OLD_ID.slice(1)}`, `scan-${NEW_ID}0`, `scan-${OLD_ID}${OLD_ID.slice(1)}`, `scan-${NEW_ID.toUpperCase()}`, "Kitchen"]) {
    assert.equal(bundleScanName(undefined, `${name}.zip`), name);
  }
  assert.equal(bundleScanName("Lab", `scan-${NEW_ID}.zip`), "Lab"); // bundle.json's name comes first
});

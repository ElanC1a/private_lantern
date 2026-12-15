// Frosted glass must survive the production build. The build minifies CSS with Lightning CSS for
// the browsers in vite.config.js (build.target). Written as
//     backdrop-filter: blur(8px);
//     -webkit-backdrop-filter: blur(8px);
// it treats the two as one property set twice and keeps only the last, the prefixed one, which
// only Safari reads: Chrome, Edge and Firefox then drew no blur at all, while the dev server (no
// minifying) did. Prefixed first, then standard, keeps both. This runs every stylesheet through
// the same minifier and checks each rule that blurs keeps both spellings.
//
//   node --test scripts/test-css-prefixes.mjs

import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import { join, relative } from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { transform } from "lightningcss";
import config from "../vite.config.js";

const root = fileURLToPath(new URL("..", import.meta.url));

// build.target's esbuild names ("safari15.4", "ios15.4", "chrome105") as Lightning CSS targets.
function targets(list) {
  const names = { safari: "safari", ios: "ios_saf", chrome: "chrome", edge: "edge", firefox: "firefox" };
  const out = {};
  for (const entry of list) {
    const [, name, major, minor = "0"] = /^([a-z]+)(\d+)(?:\.(\d+))?$/.exec(entry);
    assert.ok(names[name], `unknown build target ${entry}`);
    out[names[name]] = (Number(major) << 16) | (Number(minor) << 8);
  }
  return out;
}

function stylesheets(dir) {
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const path = join(dir, entry.name);
    if (entry.isDirectory()) return stylesheets(path);
    return entry.name.endsWith(".css") ? [path] : [];
  });
}

test("every blurring rule keeps backdrop-filter and -webkit-backdrop-filter after the build", () => {
  const browsers = targets(config.build.target);
  let checked = 0;
  for (const file of stylesheets(join(root, "src"))) {
    const code = transform({ filename: file, code: readFileSync(file), minify: true, targets: browsers }).code.toString();
    for (const [block] of code.matchAll(/\{[^{}]*\}/g)) {
      const webkit = /-webkit-backdrop-filter:/.test(block);
      const standard = /(^|[{;])backdrop-filter:/.test(block);
      if (!webkit && !standard) continue;
      checked++;
      assert.ok(webkit && standard, `${relative(root, file)}: ${block} — write -webkit-backdrop-filter before backdrop-filter`);
    }
  }
  assert.ok(checked > 0, "no backdrop-filter found: is the check still looking at the right files?");
});

test("the check catches the order that breaks", () => {
  const code = transform({ filename: "a.css", code: Buffer.from(".a{backdrop-filter:blur(2px);-webkit-backdrop-filter:blur(2px)}"), minify: true, targets: targets(config.build.target) }).code.toString();
  assert.doesNotMatch(code, /[{;]backdrop-filter:/, "Lightning CSS no longer drops it: the comment above can go");
});

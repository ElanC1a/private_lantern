import { chromium } from "./lib.mjs";
import { readFileSync } from "node:fs";
const svg = readFileSync(process.argv[2]);
const out = process.argv[3];
const b = await chromium.launch({ executablePath: process.env.CHROMIUM || undefined, args: ["--headless=new"] });
for (const scheme of ["light", "dark"]) {
  const ctx = await b.newContext({ viewport: { width: 560, height: 560 }, colorScheme: scheme });
  const p = await ctx.newPage();
  await ctx.route("**/*", (r) => r.abort());
  const bg = scheme === "light" ? "#ffffff" : "#1c1c1e";
  await p.setContent(`<html><body style="margin:0;background:${bg};display:grid;place-items:center;height:560px"><img width="512" height="512" src="data:image/svg+xml;base64,${svg.toString("base64")}"></body></html>`);
  await p.waitForTimeout(300);
  await p.screenshot({ path: `${out}/favicon-${scheme}.png`, clip: { x: 24, y: 24, width: 512, height: 512 } });
  await ctx.close();
}
await b.close();

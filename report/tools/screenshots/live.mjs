import { chromium, context, APP, OUT } from "./lib.mjs";
const b = await chromium.launch({ executablePath: process.env.CHROMIUM || undefined,
  args: ["--headless=new", "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist",
    "--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream", `--use-file-for-fake-video-capture=${OUT}/cam.mjpeg`] });
let n = 0;
const api = (url, m, json) => {
  if (url.pathname.includes("/live/") && (url.pathname.endsWith("/messages") || url.pathname.endsWith("/frames"))) {
    n++;
    const cov = [true, true, true, true, true, false, false, true, true, true, false, true];
    const msgs = [{ type: "progress", frames: 34, registered: 31, points: 6120, coverage: cov, coverage_source: "model", complete: false,
      hints: [{ code: "uncovered_directions", message: "Some directions are not filmed yet. Turn to fill the gaps." }] }];
    if (url.pathname.endsWith("/frames")) msgs.unshift({ type: "frame", accepted: true, name: `frame_${String(n).padStart(5, "0")}.jpg` });
    return json({ messages: msgs });
  }
  return null;
};
for (const [name, theme, lang] of [["live-hud-phone", "light", "en"], ["live-hud-phone-de", "dark", "de"]]) {
  const { ctx, page } = await context(b, { viewport: { width: 390, height: 844 }, touch: true, theme, lang, api });
  await page.goto(`${APP}/scan?mode=live`);
  await page.waitForTimeout(2500);
  await page.getByRole("button", { name: /Start live scan|Live-Scan starten/ }).click();
  await page.waitForTimeout(8000);
  await page.screenshot({ path: `${OUT}/raw/${name}.png` });
  await ctx.close();
}
await b.close();

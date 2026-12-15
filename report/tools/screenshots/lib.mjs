import { createRequire } from "node:module";
// Playwright is resolved from PLAYWRIGHT_MODULES (a node_modules directory with playwright), else from here.
const require = createRequire(process.env.PLAYWRIGHT_MODULES ? process.env.PLAYWRIGHT_MODULES.replace(/\/?$/, "/") : import.meta.url);
export const { chromium, devices } = require("playwright");
export const APP = "http://127.0.0.1:5210";
export const API = "http://127.0.0.1:5299";
export const OUT = process.env.SHOTS_DIR || new URL("./shots", import.meta.url).pathname; // raw screenshots
export const RULES = {
  min_seconds: 2, max_seconds: 1800, min_short_side: 360, max_upload_bytes: 3e9,
  recommended_min_seconds: 30, recommended_max_seconds: 300, recommended_short_side: 720,
  frames_per_second: 3, max_frames_per_second: 10, short_video_frames: 60, max_frames: 900,
  max_image_size: 1280, mapped_frames: 300,
};
export async function launch() {
  return chromium.launch({
    executablePath: process.env.CHROMIUM || undefined,
    args: ["--headless=new", "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist",
      "--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"],
  });
}
// every call to the API is answered here; anything else outside the app is blocked
export async function context(browser, { viewport = { width: 1280, height: 820 }, theme = "light", lang = "en", touch = false, dsf = 2, seen = true, extra = {}, init, api } = {}) {
  const ctx = await browser.newContext({ viewport, deviceScaleFactor: dsf, hasTouch: touch, isMobile: touch, permissions: ["camera"], reducedMotion: "no-preference", colorScheme: theme, ...extra });
  await ctx.addInitScript(([theme, lang, seen]) => {
    try {
      localStorage.setItem("roomreset.theme", theme);
      localStorage.setItem("roomreset.language", lang);
      if (seen) for (const k of ["ar", "live", "upload"]) localStorage.setItem("roomreset.help." + k, "seen");
    } catch {}
  }, [theme, lang, seen]);
  if (init) await ctx.addInitScript(init);
  await ctx.route("**/*", async (route) => {
    const url = new URL(route.request().url());
    if (url.origin === APP || url.origin === "http://127.0.0.1:5211") return route.continue();
    if (url.origin === API) {
      const m = route.request().method();
      const json = (body, status = 200) => route.fulfill({ status, contentType: "application/json", headers: { "access-control-allow-origin": "*" }, body: JSON.stringify(body) });
      if (api) { const r = api(url, m, json); if (r) return r; }
      if (url.pathname === "/api/scans/video-requirements") return json(RULES);
      if (m === "POST" && url.pathname === "/api/scans") return json({ id: "0f3a9c2e7b5d4e1fa6c8d9b0e2f4a6c8", status: "collecting", num_frames: 0, num_registered: 0, num_points: 0 }, 201);
      if (url.pathname.endsWith("/start")) return json({ messages: [{ type: "ready", scan_id: "x", frames: 0 }] });
      if (url.pathname.endsWith("/messages")) return json({ messages: [] });
      if (url.pathname.endsWith("/frames")) return json({ messages: [{ type: "frame", accepted: true, name: "frame_00001.jpg" }] });
      if (m === "OPTIONS") return route.fulfill({ status: 204, headers: { "access-control-allow-origin": "*", "access-control-allow-methods": "*", "access-control-allow-headers": "*" } });
      return json({ detail: { code: "scan_not_found", message: "This scan does not exist.", hint: "" } }, 404);
    }
    return route.abort();
  });
  const page = await ctx.newPage();
  page.on("pageerror", (e) => console.log("PAGEERROR", e.message));
  return { ctx, page };
}

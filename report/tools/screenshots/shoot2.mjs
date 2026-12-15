import { launch, context, APP, OUT } from "./lib.mjs";
const only = process.argv.slice(2);
const D = `${OUT}/raw`;
const want = (n) => only.length === 0 || only.includes(n);
const b = await launch();
const DESK = { width: 1600, height: 1000 };
const PHONE = { viewport: { width: 390, height: 844 }, touch: true };
let n = 0;
const liveApi = (url, m, json) => {
  if (url.pathname.endsWith("/frames") && url.pathname.includes("/live/")) {
    n++;
    const cov = Array.from({ length: 12 }, (_, i) => i < Math.min(12, 3 + Math.floor(n / 3)) && i !== 7);
    return json({ messages: [
      { type: "frame", accepted: true, name: `frame_${String(n).padStart(5, "0")}.jpg` },
      { type: "progress", frames: n + 20, registered: n + 17, points: 4200 + n * 150, coverage: cov, coverage_source: "model", complete: false,
        hints: [{ code: "uncovered_directions", message: "Turn towards the parts of the room you have not filmed yet." }] },
    ] });
  }
  if (url.pathname.endsWith("/messages")) return json({ messages: [] });
  return null;
};
if (want("live")) {
  for (const [name, theme, lang] of [["live-hud-phone", "light", "en"], ["live-hud-phone-de", "dark", "de"]]) {
    n = 0;
    const { ctx, page } = await context(b, { ...PHONE, theme, lang, api: liveApi });
    await page.goto(`${APP}/scan?mode=live`);
    await page.waitForTimeout(2500);
    await page.getByRole("button", { name: /Start live scan|Live-Scan starten/ }).click();
    await page.waitForTimeout(9000);
    await page.screenshot({ path: `${D}/${name}.png` });
    await ctx.close();
  }
}
if (want("help")) {
  for (const [name, opt, url] of [["help-live-phone", PHONE, "/scan?mode=live"], ["help-upload-desk", { viewport: DESK }, "/scan?mode=upload"], ["help-ar-phone", PHONE, "/scan?mode=xr"]]) {
    const { ctx, page } = await context(b, { ...opt, seen: false });
    await page.goto(APP + url);
    await page.waitForTimeout(2500);
    await page.locator(".help-button").first().click();
    await page.waitForTimeout(1200);
    await page.screenshot({ path: `${D}/${name}.png` });
    await ctx.close();
  }
}
if (want("drag")) {
  const now = Date.now();
  const scans = [
    ["4f1c8e2a9b7d4c3e8a6f2b1d0c9e8a7b", "Lab G51 · before", "AR", 46, 61234],
    ["8a2b4c6d8e0f4a1b3c5d7e9f1a2b3c4d", "Lab G51 · after", "AR", 30, 58810],
    ["1b3d5f7a9c2e4b6d8f0a1c3e5b7d9f2a", "Seminar room · Monday", "Live", 120, 84211],
    ["9e8d7c6b5a4f4e3d2c1b0a9f8e7d6c5b", "Seminar room · Friday", "Upload", 200, 79554],
  ];
  const init = `try { localStorage.setItem("lantern.scans", JSON.stringify(${JSON.stringify(scans)}.map(([id, name, mode, h, points]) => ({ id, name, defaultName: name, mode, createdAt: new Date(${now} - h*60000).toISOString(), status: "ok", points, sizeMb: Math.round(points/400) })))); localStorage.setItem("roomreset.hiddenExamples", JSON.stringify(["a1b2c3","d4e5f6","g7h8i9","p7q8r9","j1k2l3","m4n5o6","s1t2u3","v4w5x6"])); } catch {}`;
  const api = (url, m, json) => {
    const id = url.pathname.match(/^\/api\/scans\/([0-9a-f]{32})$/)?.[1];
    if (id) { const s = scans.find((x) => x[0] === id); return json({ id, status: "ok", num_frames: 120, num_registered: 118, num_points: s ? s[4] : 1000, error: null, progress: null, preview: null }); }
    if (url.pathname === "/api/comparisons") return json([]);
    return null;
  };
  for (const [name, theme, view] of [["drag-desk", "light", "List"], ["drag-desk-full", "light", "Full"], ["drag-desk-dark", "dark", "Full"]]) {
    const { ctx, page } = await context(b, { viewport: { width: 1400, height: 900 }, theme, init, api });
    await page.goto(`${APP}/scans`);
    await page.waitForTimeout(2000);
    await page.getByRole("tab", { name: /^Scans/ }).first().click().catch(() => {});
    await page.getByRole("button", { name: view, exact: true }).click().catch((e) => console.log("view", e.message));
    await page.waitForTimeout(1500);
    await page.screenshot({ path: `${D}/${name}-rest.png` });
    const cards = page.locator(".scan-card");
    console.log("cards", await cards.count());
    const a = await cards.nth(0).boundingBox(), c = await cards.nth(1).boundingBox();
    await page.mouse.move(a.x + a.width / 2, a.y + a.height / 2);
    await page.mouse.down();
    for (let i = 1; i <= 14; i++) await page.mouse.move(a.x + a.width / 2 + ((c.x - a.x) * i) / 14 + 20, a.y + a.height / 2 + ((c.y - a.y) * i) / 14 + 10, { steps: 2 });
    await page.waitForTimeout(500);
    await page.screenshot({ path: `${D}/${name}.png` });
    await page.mouse.up();
    await ctx.close();
  }
}
if (want("viewerdark")) {
  for (const [name, theme, lang, opt] of [["viewer-dark-desk", "dark", "en", { viewport: DESK }], ["viewer-de-phone", "light", "de", PHONE], ["viewer-phone", "light", "en", PHONE]]) {
    const { ctx, page } = await context(b, { ...opt, theme, lang });
    await page.goto(`${APP}/scans/d4e5f6`);
    await page.getByRole("tab", { name: /Changes|Änderungen/ }).first().click().catch(() => {});
    await page.waitForTimeout(7000);
    await page.screenshot({ path: `${D}/${name}.png`, fullPage: opt.touch === true });
    await ctx.close();
  }
}
await b.close();

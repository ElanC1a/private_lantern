import { launch, context, APP, OUT } from "./lib.mjs";
const only = process.argv.slice(2);
const want = (n) => only.length === 0 || only.includes(n);
const D = `${OUT}/final`;
import { mkdirSync } from "node:fs"; mkdirSync(D, { recursive: true });
const b = await launch();
const DESK = { width: 1280, height: 1000 };
async function clipMain(page, pad = 24, maxH) {
  const box = await page.locator("main").first().boundingBox();
  const h = Math.min(maxH ?? box.height + 2 * pad, (await page.viewportSize()).height - Math.max(0, box.y - pad));
  return { x: Math.max(0, box.x - pad), y: Math.max(0, box.y - pad), width: Math.min(box.width + 2 * pad, DESK.width), height: h };
}
if (want("viewer")) {
  for (const [name, id, theme, pick] of [["viewer", "d4e5f6", "light", null], ["viewer-lecture", "a1b2c3", "light", null], ["viewer-dark", "d4e5f6", "dark", null], ["viewer-tent", "p7q8r9", "light", null]]) {
    const { ctx, page } = await context(b, { viewport: DESK, theme });
    await page.goto(`${APP}/scans/${id}`);
    await page.getByRole("tab", { name: /Changes/ }).first().click().catch(() => {});
    await page.waitForTimeout(6000);
    if (pick) await page.getByText(/Chair-sized object/).first().click().catch((e) => console.log(e.message));
    await page.waitForTimeout(3000);
    await page.screenshot({ path: `${D}/${name}.png`, clip: { x: 116, y: 64, width: 1048, height: 735 } });
    await ctx.close();
  }
}
if (want("newscan")) {
  for (const [name, url, lang, theme] of [["newscan-ar", "/scan?mode=xr", "en", "light"], ["newscan-live", "/scan?mode=live", "en", "light"], ["newscan-de-dark", "/scan?mode=live", "de", "dark"]]) {
    const { ctx, page } = await context(b, { viewport: DESK, lang, theme });
    await page.goto(APP + url);
    await page.waitForTimeout(5000);
    await page.screenshot({ path: `${D}/${name}.png`, clip: { x: 0, y: 58, width: 1280, height: 742 } });
    await ctx.close();
  }
}
await b.close();

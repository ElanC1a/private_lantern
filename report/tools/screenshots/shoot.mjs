import { launch, context, APP, OUT } from "./lib.mjs";
import { mkdirSync } from "node:fs";
const only = process.argv.slice(2);
const D = `${OUT}/raw`; mkdirSync(D, { recursive: true });
const want = (n) => only.length === 0 || only.includes(n);
const b = await launch();
const DESK = { width: 1600, height: 1000 };
const PHONE = { viewport: { width: 390, height: 844 }, touch: true };
const settle = (p, ms = 1500) => p.waitForTimeout(ms);

if (want("viewer")) {
  for (const id of ["a1b2c3", "d4e5f6", "g7h8i9", "p7q8r9"]) {
    const { ctx, page } = await context(b, { viewport: DESK });
    await page.goto(`${APP}/scans/${id}`);
    await page.getByRole("tab", { name: /Changes/ }).first().click().catch(() => {});
    await settle(page, 7000);
    await page.screenshot({ path: `${D}/viewer-${id}.png` });
    await ctx.close();
  }
}
if (want("newscan")) {
  for (const [name, opt, url, lang, theme] of [
    ["newscan-desk-live", { viewport: DESK }, "/scan?mode=live", "en", "light"],
    ["newscan-desk-upload", { viewport: DESK }, "/scan?mode=upload", "en", "light"],
    ["newscan-desk-ar", { viewport: DESK }, "/scan?mode=xr", "en", "light"],
    ["newscan-desk-de-dark", { viewport: DESK }, "/scan?mode=live", "de", "dark"],
    ["newscan-phone-live", PHONE, "/scan?mode=live", "en", "light"],
    ["newscan-phone-de", PHONE, "/scan?mode=live", "de", "light"],
    ["newscan-phone-dark", PHONE, "/scan?mode=live", "en", "dark"],
  ]) {
    const { ctx, page } = await context(b, { ...opt, lang, theme });
    await page.goto(APP + url);
    await settle(page, 4000);
    await page.screenshot({ path: `${D}/${name}.png` });
    await ctx.close();
  }
}
if (want("states")) {
  for (const [name, opt, url, theme] of [
    ["failed-desk", { viewport: DESK }, "/scans/s1t2u3", "light"],
    ["incomplete-desk", { viewport: DESK }, "/scans/m4n5o6", "light"],
    ["empty-desk", { viewport: DESK }, "/scans", "light"],
    ["empty-desk-dark", { viewport: DESK }, "/scans", "dark"],
    ["notfound-desk", { viewport: DESK }, "/does-not-exist", "light"],
    ["notfound-phone", PHONE, "/does-not-exist", "light"],
    ["welcome-desk", { viewport: DESK }, "/", "light"],
    ["about-desk", { viewport: DESK }, "/about", "light"],
  ]) {
    const { ctx, page } = await context(b, { ...opt, theme });
    await page.goto(APP + url);
    await settle(page, 5000);
    await page.screenshot({ path: `${D}/${name}.png` });
    await ctx.close();
  }
}
if (want("myscans")) {
  for (const [name, opt, theme] of [["myscans-desk", { viewport: DESK }, "light"], ["myscans-desk-dark", { viewport: DESK }, "dark"], ["myscans-phone", PHONE, "light"]]) {
    const { ctx, page } = await context(b, { ...opt, theme });
    await page.goto(`${APP}/scans`);
    await settle(page, 1500);
    await page.getByRole("tab", { name: /Comparisons/ }).first().click().catch((e) => console.log("tab", e.message));
    await settle(page, 2500);
    await page.screenshot({ path: `${D}/${name}.png` });
    await ctx.close();
  }
}
await b.close();

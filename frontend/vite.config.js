import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import { readFile, stat } from "node:fs/promises";

function resultsFile(id) {
  return new URL(`../backend/data/${id}/results.json`, import.meta.url);
}

async function availableBenchmarks(benchmarks) {
  const entries = await Promise.all(Object.entries(benchmarks).map(async ([id, label]) => {
    try {
      const { mtimeMs } = await stat(resultsFile(id));
      return { id, label, modified: mtimeMs };
    } catch (error) {
      if (error.code === "ENOENT") return null;
      throw error;
    }
  }));
  return entries.filter(Boolean).sort((a, b) => b.modified - a.modified);
}

export default defineConfig({
  plugins: [react(), {
    name: "local-alignment-results",
    configureServer(server) {
      const registry = new URL("../backend/benchmarks/debug_reports.json", import.meta.url);
      server.middlewares.use("/__debug/alignment-results.json", async (req, res) => {
        try {
          const benchmarks = JSON.parse(await readFile(registry, "utf8"));
          const params = new URL(req.url, "http://localhost").searchParams;
          const id = params.get("benchmark") ?? "alignment-benchmark";
          if (!Object.hasOwn(benchmarks, id)) {
            res.statusCode = 404;
            return res.end("Unknown benchmark.");
          }
          const json = params.has("list") ? JSON.stringify(await availableBenchmarks(benchmarks)) : await readFile(resultsFile(id));
          res.setHeader("Content-Type", "application/json");
          res.setHeader("Cache-Control", "no-store");
          res.end(json);
        } catch (error) {
          res.statusCode = error.code === "ENOENT" ? 404 : 500;
          res.end("Could not read the local alignment benchmark.");
        }
      });
    },
  }],
  server: {
    host: true,
    port: 3000,
  },
  // The oldest browsers the app is built for. Vite's default ("baseline widely available": Safari
  // 16.4, Chrome 111, Firefox 114) leaves out iPhones that stop at iOS 15 (iPhone 6s, 7, first SE),
  // which are still about. Safari 15.4 is where the app's own needs start (:has(), dvh, Array.at,
  // findLast, :focus-visible); newer syntax in the code and its packages is rewritten for it.
  // Newer features are only used where the page checks for them first (WebXR, Fullscreen API,
  // View Transitions, requestVideoFrameCallback, OffscreenCanvas, DecompressionStream).
  build: {
    target: ["safari15.4", "ios15.4", "chrome105", "edge105", "firefox110"],
  },
});

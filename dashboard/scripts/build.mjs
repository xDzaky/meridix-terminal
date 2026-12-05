import { copyFileSync, existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { stripTypeScriptTypes } from "node:module";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const srcDir = join(root, "src");
const distDir = join(root, "dist");
const assetsDir = join(distDir, "assets");

mkdirSync(assetsDir, { recursive: true });

// Compile chart.ts, backtest_lab.ts, and app.ts into a single clean ES module bundle using Node 26 stripTypeScriptTypes
const chartTs = readFileSync(join(srcDir, "chart.ts"), "utf-8")
  .replace(/^import type .*$/gm, "")
  .replace(/^export (function|interface|type) /gm, "$1 ");
const labTs = readFileSync(join(srcDir, "backtest_lab.ts"), "utf-8")
  .replace(/^import type .*$/gm, "")
  .replace(/^export function /gm, "function ");
const appTs = readFileSync(join(srcDir, "app.ts"), "utf-8")
  .replace(/^import \{[\s\S]*?\} from "\.\/chart\.ts";$/gm, "")
  .replace(/^import type .*from "\.\/chart\.ts";$/gm, "")
  .replace(/^import \{ renderAutopsyScatterChart, renderEquityCurveChart, renderHistoricalReplayChart \}.*$/gm, "")
  .replace(/^import type [\s\S]*?from "\.\/types\.ts";$/gm, "");

const combinedTs = `${chartTs}\n\n${labTs}\n\n${appTs}`;
const compiledJs = stripTypeScriptTypes(combinedTs, { mode: "strip" });
writeFileSync(join(assetsDir, "app.js"), compiledJs, "utf-8");

// Bundle TradingView lightweight-charts standalone runtime into dist/assets/
const lwcSrc = join(root, "node_modules", "lightweight-charts", "dist", "lightweight-charts.standalone.production.js");
if (existsSync(lwcSrc)) {
  copyFileSync(lwcSrc, join(assetsDir, "lightweight-charts.js"));
}

// Concatenate single-source-of-truth tokens.css + main.css
const tokensCss = readFileSync(join(srcDir, "styles", "tokens.css"), "utf-8");
const mainCss = readFileSync(join(srcDir, "styles", "main.css"), "utf-8");
writeFileSync(join(assetsDir, "styles.css"), `${tokensCss}\n${mainCss}`, "utf-8");

// Copy index.html + app.html (for Cloudflare Pages pretty-URL routing) + landing.html + extracted landing images
const html = readFileSync(join(srcDir, "index.html"), "utf-8");
writeFileSync(join(distDir, "index.html"), html, "utf-8");
writeFileSync(join(distDir, "app.html"), html, "utf-8");

const landingSrc = join(srcDir, "landing.html");
if (existsSync(landingSrc)) {
  copyFileSync(landingSrc, join(distDir, "landing.html"));
}
const workerSrc = join(root, "worker.js");
if (existsSync(workerSrc)) {
  copyFileSync(workerSrc, join(distDir, "_worker.js"));
}
for (const imgName of ["hero-bg.jpg", "meridian-globe.jpg", "logo.avif"]) {
  const imgSrc = join(srcDir, "assets", imgName);
  if (existsSync(imgSrc)) {
    copyFileSync(imgSrc, join(assetsDir, imgName));
  }
}

process.stdout.write("Built dashboard/dist/ successfully (landing.html, index.html, assets/styles.css, assets/app.js, assets/lightweight-charts.js)\n");

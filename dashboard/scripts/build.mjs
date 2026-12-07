import { execFileSync } from "node:child_process";
import { copyFileSync, existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { stripTypeScriptTypes } from "node:module";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const srcDir = join(root, "src");
const distDir = join(root, "dist");
const assetsDir = join(distDir, "assets");

mkdirSync(assetsDir, { recursive: true });

// Compile auth.ts, wallet_connector.ts, chart.ts, backtest_lab.ts, and app.ts into a single clean ES module bundle
const stripModuleExports = (code) =>
  code
    .replace(/^import type .*$/gm, "")
    .replace(/^import \{[\s\S]*?\} from "\.\/[^"]+";$/gm, "")
    .replace(/^export (async function|function|interface|type|class) /gm, "$1 ");

const authTs = stripModuleExports(readFileSync(join(srcDir, "auth.ts"), "utf-8"));
const walletTs = stripModuleExports(readFileSync(join(srcDir, "wallet_connector.ts"), "utf-8"));
const chartTs = stripModuleExports(readFileSync(join(srcDir, "chart.ts"), "utf-8"));
const replayTs = stripModuleExports(readFileSync(join(srcDir, "replay_recorder.ts"), "utf-8"));
const labTs = stripModuleExports(readFileSync(join(srcDir, "backtest_lab.ts"), "utf-8"));
const appTs = readFileSync(join(srcDir, "app.ts"), "utf-8")
  .replace(/^import \{[\s\S]*?\} from "\.\/chart\.ts";$/gm, "")
  .replace(/^import type .*from "\.\/chart\.ts";$/gm, "")
  .replace(/^import \{[\s\S]*?\} from "\.\/replay_recorder\.ts";$/gm, "")
  .replace(/^import type .*from "\.\/replay_recorder\.ts";$/gm, "")
  .replace(/^import \{ renderAutopsyScatterChart, renderEquityCurveChart, renderHistoricalReplayChart \}.*$/gm, "")
  .replace(/^import \{[\s\S]*?\} from "\.\/auth\.ts";$/gm, "")
  .replace(/^import \{[\s\S]*?\} from "\.\/wallet_connector\.ts";$/gm, "")
  .replace(/^import type [\s\S]*?from "\.\/types\.ts";$/gm, "");

const combinedTs = `${authTs}\n\n${walletTs}\n\n${chartTs}\n\n${replayTs}\n\n${labTs}\n\n${appTs}`;
const compiledJs = stripTypeScriptTypes(combinedTs, { mode: "strip" });
writeFileSync(join(assetsDir, "app.js"), compiledJs, "utf-8");

const onboardingTs = stripModuleExports(readFileSync(join(srcDir, "onboarding.ts"), "utf-8"));
const compiledOnboardingJs = stripTypeScriptTypes(`${authTs}\n\n${walletTs}\n\n${onboardingTs}`, { mode: "strip" });
writeFileSync(join(assetsDir, "onboarding.js"), compiledOnboardingJs, "utf-8");

// Compile institutional MERIDIX Terminal (terminal_views.ts + terminal_app.ts -> dist/assets/terminal.js)
const termViewsTs = stripModuleExports(readFileSync(join(srcDir, "terminal_views.ts"), "utf-8"));
const termAppTs = stripModuleExports(readFileSync(join(srcDir, "terminal_app.ts"), "utf-8"));
const compiledTermJs = stripTypeScriptTypes(`${termViewsTs}\n\n${termAppTs}`, { mode: "strip" });
writeFileSync(join(assetsDir, "terminal.js"), compiledTermJs, "utf-8");

// Bundle TradingView lightweight-charts standalone runtime into dist/assets/
const lwcSrc = join(root, "node_modules", "lightweight-charts", "dist", "lightweight-charts.standalone.production.js");
if (existsSync(lwcSrc)) {
  copyFileSync(lwcSrc, join(assetsDir, "lightweight-charts.js"));
}

// Concatenate single-source-of-truth tokens.css + main.css (and tokens.css + terminal.css)
const tokensCss = readFileSync(join(srcDir, "styles", "tokens.css"), "utf-8");
const mainCss = readFileSync(join(srcDir, "styles", "main.css"), "utf-8");
writeFileSync(join(assetsDir, "styles.css"), `${tokensCss}\n${mainCss}`, "utf-8");
const terminalCss = readFileSync(join(srcDir, "styles", "terminal.css"), "utf-8");
writeFileSync(join(assetsDir, "terminal.css"), `${tokensCss}\n${terminalCss}`, "utf-8");

// Copy index.html + terminal.html + app.html + landing.html + extracted landing images
const html = readFileSync(join(srcDir, "index.html"), "utf-8");
writeFileSync(join(distDir, "index.html"), html, "utf-8");
const terminalHtml = readFileSync(join(srcDir, "terminal.html"), "utf-8");
writeFileSync(join(distDir, "terminal.html"), terminalHtml, "utf-8");
writeFileSync(join(distDir, "app.html"), terminalHtml, "utf-8");

const landingSrc = join(srcDir, "landing.html");
if (existsSync(landingSrc)) {
  copyFileSync(landingSrc, join(distDir, "landing.html"));
}
const onboardingSrc = join(srcDir, "onboarding.html");
if (existsSync(onboardingSrc)) {
  copyFileSync(onboardingSrc, join(distDir, "onboarding.html"));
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

// SEC-05: Compile static minified Tailwind CSS for landing.html (zero runtime CDN JIT)
const twBin = join(root, "node_modules", ".bin", "tailwindcss");
const twInput = join(srcDir, "styles", "landing.input.css");
const twConfig = join(root, "tailwind.config.cjs");
if (existsSync(twBin) && existsSync(twInput) && existsSync(twConfig)) {
  execFileSync(
    twBin,
    ["-c", twConfig, "-i", twInput, "-o", join(distDir, "landing.css"), "--minify"],
    { cwd: root, stdio: "inherit" }
  );
}

// SEC-05: Cloudflare Pages security headers & Content-Security-Policy (_headers)
const cfHeaders = `/*
  Strict-Transport-Security: max-age=31536000; includeSubDomains; preload
  X-Content-Type-Options: nosniff
  X-Frame-Options: DENY
  Referrer-Policy: strict-origin-when-cross-origin
  Permissions-Policy: camera=(), microphone=(), geolocation=()
  Content-Security-Policy: default-src 'self'; script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net https://unpkg.com; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src 'self' https://fonts.gstatic.com; img-src 'self' data: https:; connect-src 'self' wss: https://*.supabase.co https://api.hyperliquid.xyz https://api.hyperliquid-testnet.xyz; frame-ancestors 'none'; base-uri 'self'; form-action 'self';

/app
  Content-Security-Policy: default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src 'self' https://fonts.gstatic.com; img-src 'self' data: https:; connect-src 'self' wss: https://*.supabase.co https://api.hyperliquid.xyz https://api.hyperliquid-testnet.xyz; frame-ancestors 'none'; base-uri 'self'; form-action 'self';

/app/*
  Content-Security-Policy: default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src 'self' https://fonts.gstatic.com; img-src 'self' data: https:; connect-src 'self' wss: https://*.supabase.co https://api.hyperliquid.xyz https://api.hyperliquid-testnet.xyz; frame-ancestors 'none'; base-uri 'self'; form-action 'self';
`;
writeFileSync(join(distDir, "_headers"), cfHeaders, "utf-8");

process.stdout.write("Built dashboard/dist/ successfully (landing.html, landing.css, _headers, index.html, app.html, assets/)\n");

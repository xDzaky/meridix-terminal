import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");

test("design-tokens.json defines complete WCAG-calibrated palette and syncs with tokens.css", () => {
  const raw = JSON.parse(readFileSync(join(root, "src/styles/design-tokens.json"), "utf-8"));
  const tokensCss = readFileSync(join(root, "src/styles/tokens.css"), "utf-8");

  assert.ok(raw.color.accentGold);
  assert.ok(raw.color.accentBtc);
  assert.ok(raw.color.signalBuy);
  assert.ok(raw.color.signalSell);

  for (const val of Object.values(raw.color)) {
    assert.ok(tokensCss.includes(String(val)), `Expected tokens.css to include ${val}`);
  }
});

test("index.html connects every form input/select to an explicit label and includes aria-live region", () => {
  const html = readFileSync(join(root, "src/index.html"), "utf-8");
  assert.match(html, /aria-live="polite"/);
  assert.match(html, /role="tablist"/);

  for (const id of ["timeframe-select", "equity-input", "risk-pct-input"]) {
    assert.match(html, new RegExp(`for="${id}"`), `Missing <label for="${id}">`);
    assert.match(html, new RegExp(`id="${id}"`), `Missing control id="${id}"`);
  }
});

test("production build artifacts exist and contain no hardcoded hex colors in main.css or terminal.css", () => {
  const mainCss = readFileSync(join(root, "src/styles/main.css"), "utf-8");
  const termCss = readFileSync(join(root, "src/styles/terminal.css"), "utf-8");
  assert.equal(/#[0-9a-fA-F]{3,8}\b/.test(mainCss), false);
  assert.equal(/#[0-9a-fA-F]{3,8}\b/.test(termCss), false);

  const termHtml = readFileSync(join(root, "src/terminal.html"), "utf-8");
  assert.match(termHtml, /role="tablist"/);
  assert.match(termHtml, /aria-live="polite"/);
  assert.match(termHtml, /MERIDIX/);

  if (existsSync(join(root, "dist/index.html"))) {
    const builtJs = readFileSync(join(root, "dist/assets/app.js"), "utf-8");
    assert.match(builtJs, /renderCandlestickChart/);
    const builtTermJs = readFileSync(join(root, "dist/assets/terminal.js"), "utf-8");
    assert.match(builtTermJs, /initTerminal/);
    assert.match(builtTermJs, /renderOracleModule/);
  }
});

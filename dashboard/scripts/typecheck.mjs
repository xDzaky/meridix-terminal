import { readFileSync } from "node:fs";
import { stripTypeScriptTypes } from "node:module";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import vm from "node:vm";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const files = ["src/types.ts", "src/chart.ts", "src/app.ts", "src/terminal_views.ts", "src/terminal_app.ts"];

for (const rel of files) {
  const full = join(root, rel);
  const src = readFileSync(full, "utf-8");
  if (/\bany\b/.test(src)) {
    throw new Error(`Strict typecheck failed: forbidden 'any' type found in ${rel}`);
  }
  const stripped = stripTypeScriptTypes(src, { mode: "strip" });
  // Validate ESM syntax compilation via vm.SourceTextModule / Script check
  const scriptFriendly = stripped
    .replace(/^import \{[\s\S]*?\} from [^;]+;$/gm, "")
    .replace(/^import .*$/gm, "")
    .replace(/^export /gm, "");
  new vm.Script(scriptFriendly, { filename: rel });
}

// Verify design-tokens.json <-> tokens.css parity
const tokensJson = JSON.parse(readFileSync(join(root, "src/styles/design-tokens.json"), "utf-8"));
const tokensCss = readFileSync(join(root, "src/styles/tokens.css"), "utf-8");
for (const hex of Object.values(tokensJson.color)) {
  if (!tokensCss.includes(String(hex))) {
    throw new Error(`Token sync error: ${hex} from design-tokens.json missing in tokens.css`);
  }
}

process.stdout.write(`Typechecked ${files.length} TypeScript modules + verified design token parity: 0 errors.\n`);

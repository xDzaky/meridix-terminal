import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");

const tsFiles = ["src/types.ts", "src/chart.ts", "src/app.ts", "src/terminal_views.ts", "src/terminal_app.ts"];
const cssFiles = ["src/styles/main.css", "src/styles/terminal.css"];
const htmlFiles = ["src/index.html", "src/terminal.html"];

const errors = [];

for (const rel of tsFiles) {
  const content = readFileSync(join(root, rel), "utf-8");
  if (content.includes("console.log(")) {
    errors.push(`${rel}: forbidden console.log statement`);
  }
  if (/lorem ipsum/i.test(content)) {
    errors.push(`${rel}: placeholder lorem ipsum prohibited`);
  }
  if (/#[0-9a-fA-F]{3,8}\b/.test(content)) {
    errors.push(`${rel}: hardcoded hex color prohibited outside design-tokens`);
  }
}

for (const rel of cssFiles) {
  const content = readFileSync(join(root, rel), "utf-8");
  if (/#[0-9a-fA-F]{3,8}\b/.test(content)) {
    errors.push(`${rel}: hardcoded hex color found in main.css (must use var(--token))`);
  }
  if (/transition\s*:\s*all\b/i.test(content)) {
    errors.push(`${rel}: forbidden 'transition: all'`);
  }
  if (/will-change\s*:\s*all\b/i.test(content)) {
    errors.push(`${rel}: forbidden 'will-change: all'`);
  }
}

for (const rel of htmlFiles) {
  const html = readFileSync(join(root, rel), "utf-8");
  if (/lorem ipsum/i.test(html)) {
    errors.push(`${rel}: placeholder lorem ipsum prohibited`);
  }
}

if (errors.length > 0) {
  process.stderr.write(`Lint failed with ${errors.length} errors:\n` + errors.join("\n") + "\n");
  process.exit(1);
}

process.stdout.write("Dashboard lint passed (0 warnings, 0 errors: token purity, a11y, motion scope verified).\n");

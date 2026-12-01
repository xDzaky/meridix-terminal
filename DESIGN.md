# Design System — Bullion & Satoshi Quantitative Signal Terminal

## 1. Design Direction & Domain Rationale

- **Purpose:** Real-time multi-factor market signal intelligence terminal for Spot Gold (`XAU/USD`) and Bitcoin (`BTC/USDT`).
- **Audience:** Quantitative traders, macro portfolio managers, and risk operators who scan regime bias, confluence gates, execution ladders, and blackout windows repeatedly throughout London–NY sessions.
- **Tone:** Utilitarian, institutional, dense, high-contrast, quiet until an actionable gate triggers.
- **Memorable Detail:** Dual-asset semantic accenting (Bullion Gold for `XAU/USD`, Satoshi Amber-Cyan for `BTC/USDT`) paired with an interactive candlestick + SuperTrend/EMA/ATR execution ladder canvas and a prominent Macro Blackout Hard-Gate shield.
- **Anti-Slop Guardrails:** Zero purple-blue SaaS gradients, zero nested cards-inside-cards, zero decorative marketing hero sections, zero `transition: all`, and mandatory `tabular-nums` across every numeric surface.

## 2. Single Source of Truth Token Architecture

All visual primitives originate in `dashboard/src/styles/design-tokens.json` and compile into CSS custom properties in `dashboard/src/styles/tokens.css`. Neither stylesheets nor HTML5 Canvas chart renderers use ad-hoc hardcoded hex values.

### Surface & Ink Palette (WCAG 2.2 AA Verified >= 4.5:1)
- `--bg-canvas`: `#090c10` (Deep obsidian terminal ground)
- `--bg-panel`: `#10151d` (Primary instrument surface)
- `--bg-elevated`: `#161d28` (Interactive control & table header surface)
- `--border-subtle`: `#222c3c` (1px hairline structural divider)
- `--border-strong`: `#33435b` (Active focus/selection border)
- `--ink-primary`: `#edf2f7` (Contrast 16.8:1 against `--bg-panel`)
- `--ink-secondary`: `#a3b3c6` (Contrast 8.4:1 against `--bg-panel`)
- `--ink-muted`: `#78899f` (Contrast 4.9:1 against `--bg-panel`)

### Semantic Signal & Asset Tokens
- `--accent-gold`: `#e5b84b` (`XAU/USD` bullion identity & VWAP line)
- `--accent-btc`: `#38bdf8` (`BTC/USDT` identity & EMA 50 line)
- `--signal-buy`: `#22c55e` (`BUY` / `STRONG_BUY` / bullish candle / TP levels)
- `--signal-buy-bg`: `rgba(34, 197, 94, 0.14)`
- `--signal-sell`: `#f43f5e` (`SELL` / `STRONG_SELL` / bearish candle / SL level)
- `--signal-sell-bg`: `rgba(244, 63, 94, 0.14)`
- `--signal-neutral`: `#94a3b8` (`NEUTRAL` / gated state)
- `--signal-warn`: `#f59e0b` (Macro Blackout Hard Gate & Correlation Penalty alert)

### Typography, Spacing & Motion
- **Display & UI Sans:** `'IBM Plex Sans', 'Inter', system-ui, -apple-system, sans-serif`
- **Numeric & Code Mono:** `'JetBrains Mono', 'IBM Plex Mono', ui-monospace, monospace` with `font-variant-numeric: tabular-nums`
- **Concentric Radius Scale:** `--radius-sm: 6px`, `--radius-md: 10px`, `--radius-lg: 14px`
- **Responsive Breakpoints:** Mobile-first `360px` base, `768px` 2-column analytical split, `1280px` 12-column institutional workspace.

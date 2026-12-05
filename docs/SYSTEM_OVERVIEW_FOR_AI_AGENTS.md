# MERIDIX (`rt-market`) — Complete System Overview & AI Agent Reference

> **Purpose of This Document:** Designed so **any AI coding agent or engineer** opening this repository in a fresh session (even without access to GitHub commit diffs) can immediately understand the entire MERIDIX platform architecture, quant engine (**V22 Multi-Repo Cycle-Alpha**), Hyperliquid execution guards, Supabase RLS schema, Landing Page + Dashboard routing, and verification commands in under 2 minutes.

---

## 1. Platform Identity & Current State

- **Brand:** **MERIDIX** — Global Non-Custodial 24/7 Quantitative Trading & Signal Intelligence Platform
- **Assets:** `BTC/USDT` (`BTC-PERP`) & `XAU/USD` (`PAXG-PERP` on Hyperliquid)
- **Custody Model:** Strictly Non-Custodial (**Beda User = Beda Wallet**). Users connect MetaMask/Rabby and sign `ApproveAgent` (trade-only, AES-256-GCM encrypted in memory, zero withdrawal rights) + `ApproveBuilderFee` (`0.05%` = `50 tenths bps` → `0xdefBde7C8Fbf4b48f940566Cb5fC262347Fa089F`).
- **Monetization Model (HYBRID):** Fixed Monthly Subscription (`TRADER_PRO`) + On-Chain Hyperliquid Builder Fee (`0.05%`), enforced by `src/meridix/billing_guard.py`.
- **Database:** Local SQLite WAL (`data/meridix_platform.sqlite3`) + **Supabase PostgreSQL 17 + RLS** (`supabase/migrations/`, Free-Plan rate-limited adapter in `src/meridix/supabase_store.py`).
- **Frontend & Routing:**
  - `GET /` → **Landing Page** (`dashboard/src/landing.html` → `dashboard/dist/landing.html`, Neon Obsidian `#050507` + Mint `#00E599`, extracted images `/assets/hero-bg.jpg` & `/assets/meridian-globe.jpg`, 100dvh Hero, full-width light sections).
  - `GET /app` & `GET /app/*` (`/app/wallet`, `/app/backtest`, `/app/autopsy`, `/app/macro`, `/app/admin`) → **Meridix Dashboard SPA** (`dashboard/src/index.html`, zero-bundler TypeScript compiled by `dashboard/scripts/build.mjs`).
  - `GET /favicon.ico` → Inline SVG Meridix globe-meridian icon.

---

## 2. Champion Quant Engine: **V22 Multi-Repo Cycle-Alpha** (Zero Look-Ahead)

Built on top of **V21 Dual-Mode 2027** (`Mode 1 Launchpad < Rp15M → Mode 2 Aggressive Quantum ≥ Rp15M`, Early-BEP `+0.28R`, 2-SL 18h Circuit Breaker), **V22** (`src/quant/cycle_alpha_v22.py` + `src/portfolio/v22_cycle_enhanced_2027.py`) integrates 5 strictly causal mathematical pillars synthesized from open-source quantitative research:

| Pillar | Source Research | Exact Causal Logic Implemented |
| :--- | :--- | :--- |
| **1. Causal ZigZag & Bayesian Memory** | `SAIL0R34/btc-cycle-tracker` | Reversal-threshold ZigZag (`max(min_move%, ATR/price × mult)`) confirmed strictly at `confirmation_candle_index` (blocks counter-structure entries) + Laplace-smoothed online Bayesian trust weights per pattern (`prior=10.0`, `caps=[0.5, 1.5]`). |
| **2. Halving Cycle Epoch** | `giocaizzi/btc-cycles` | Exact halving epoch progress (`0.0 → 1.0`) & causal running ATH drawdown tracker. |
| **3. Cycle Bottom & Valuation Proxy** | `Bleezysmart/bitcoin-cycle-bottom-research` | 200D cost-basis MVRV proxy (`close / sma_200d`) + post-trough recovery ratio; blocks short-squeeze traps at deep bottoms & parabolic top chasing. |
| **4. 5-Pillar Composite & Reflective Evolution** | `moss-site/moss-trade-bot-skills` | Normalized `[-1, +1]` 5-pillar score (`Trend + Momentum + Mean-Reversion + OBV Volume + Volatility`), Reverse-Signal Pre-SL Tightening, and 12-trade causal Reflective Evolution Controller. |
| **5. Perp Manipulation Spike Shield** | `gameworkerkim/vibe-investing` | Flags abnormal liquidation-cascade / stop-hunt bars (`>= 3.2× ATR` with long wick or `>= 4.5×` volume burst) and triggers a 3-bar FOMO entry cooldown. |

### Verified Backtest Benchmark (Pure Real 1H Data, Modal Awal Rp5.000.000)

| Window | Engine | Final Equity | Net Return | Trades | Win/BEP % | Full SL % | Profit Factor | Sharpe | Max DD | MC95 DD | 2× Stress Return |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **Full Year (Jan–Des 2026)** | V21 Baseline | Rp186.610.397 | +3,632.21% | 266 | 84.21% | 15.79% | 3.29 | 1.95 | 47.70% | 43.02% | +2,588.92% |
| **Full Year (Jan–Des 2026)** | **V22 Cycle-Alpha** | **Rp251.217.456** | **+4,924.35%** | 212 | **84.91%** | **15.09%** | **4.13** | **2.74** | **42.45%** | **37.59%** | **+4,296.91%** |
| **Blind OOS (Jul–Des 2026)** | V21 Baseline | Rp86.618.057 | +1,632.36% | 131 | 84.73% | 15.27% | 4.34 | 2.37 | 36.28% | 35.30% | +1,135.15% |
| **Blind OOS (Jul–Des 2026)** | **V22 Cycle-Alpha** | **Rp93.403.919** | **+1,768.08%** | 117 | **86.32%** | **13.68%** | **4.84** | 2.29 | **31.76%** | **30.42%** | **+1,743.11%** |

---

## 3. Five Hyperliquid Perpetual Futures Safety Guards & Execution Stack

Implemented in `src/meridix/hl_perps_guards.py`, `src/meridix/fanout_executor.py`, and `src/meridix/reconciler.py`:
1. **Basis Offset Sync (`XAU/USD` → `PAXG-PERP`):** Projects proportional SL/TP distances onto live `PAXG-PERP` price; blocks execution if basis deviation `> 1.5%`.
2. **Isolated Margin & Leverage Caps:** Enforces `is_cross=False`, caps `BTC <= 5x` & `PAXG <= 10x`, and enforces `>= 70%` free margin.
3. **Metadata Precision Rounding (`szDecimals` & 5 Sig-Figs):** 6-hour cached `POST /info` (`{"type": "meta"}`) with `format_hl_price` and floored `format_hl_size` (0 rejected orders).
4. **Funding-Adjusted True BEP:** Includes accumulated hourly funding in True BEP and tightens trailing stop if adverse funding `> 0.05%/hr` persists for 3 hours in profit.
5. **PAXG Weekend & Spread Guard:** Blocks NEW `PAXG` entries Friday `20:45 UTC` → Sunday `22:15 UTC` or L2 spread `> 0.15%`; `BTC` stays 24/7.
6. **Idempotent `cloid` & 60s Reconciler:** `cloid = 0x + sha256(signal_id:user_id:leg)[:32]` prevents duplicate entries on retries; reconciler detects missing exchange-side Hard SL (`REARM_HARD_SL`) and flat positions (`MARKED_CLOSED`).

---

## 4. Key REST & WebSocket Endpoints (`src/api/main.py`)

| Method & Path | Purpose |
| :--- | :--- |
| `GET /` | MERIDIX Landing Page (`landing.html`, ~67 KB) |
| `GET /app`, `/app/{subpath}` | MERIDIX Dashboard SPA (`wallet`, `backtest`, `autopsy`, `macro`, `admin`) |
| `GET /api/v1/health` | Backend, Redis/Memory bus, and DB health status |
| `GET /api/v1/chart/history` | OHLCV + EMA 50/200 + VWAP ±2σ + BB + SMC/ICT Auto-Draw annotations |
| `POST /api/v1/signals/evaluate` | Real-time multi-factor signal evaluation (graceful intraday fallback for `1m`/`5m`/`30m`) |
| `GET /api/v1/meridix/overview` | Platform overview, wallet/bot status, revenue summary, Supabase sync status |
| `GET /api/v1/meridix/pnl-calendar` | AXIOM-style monthly daily PnL calendar aggregation |
| `GET /api/v1/meridix/v22/cycle-intel` | Live V22 ZigZag, Halving Progress, 200D MVRV Proxy, Moss 5-Pillar, & Perp Spike Shield |
| `GET /api/v1/meridix/guards/status` | Live status of all 5 Hyperliquid Perpetual Futures safety guards |
| `GET /api/v1/meridix/billing/status` | RBAC role, subscription validity, and on-chain Builder Fee status |
| `POST /api/v1/meridix/admin/grant-pro` | `SUPER_ADMIN` endpoint to grant `TRADER_PRO` subscription (local testnet / manual) |
| `POST /api/v1/meridix/admin/kill-switch` | `SUPER_ADMIN` global emergency halt/resume (mirrored to Supabase `platform_controls`) |
| `GET /api/v1/meridix/supabase/status` | Free-Plan Supabase rate-limit, cache hits, and circuit breaker telemetry (zero secret leak) |
| `WS /ws/signals` | Live WebSocket stream for composite signals & heartbeats |

---

## 5. Exact Repository Map (Where Everything Lives)

```text
rt-market/
├── src/
│   ├── api/            # main.py (FastAPI + non-blocking warmup), engine_service.py, autopilot.py
│   ├── quant/          # cycle_alpha_v22.py, indicators_v14..v18.py, smc_ict_volume.py, chart_annotations.py
│   ├── portfolio/      # v22_cycle_enhanced_2027.py, v21_dual_mode_2027.py, v19..v20
│   └── meridix/        # crypto_vault.py, platform_store.py, supabase_store.py, billing_guard.py,
│                       # hl_perps_guards.py, fanout_executor.py, reconciler.py
├── dashboard/
│   ├── src/            # landing.html, index.html, app.ts, chart.ts, backtest_lab.ts,
│   │                   # assets/{hero-bg,meridian-globe}.jpg, styles/{design-tokens.json,tokens.css,main.css}
│   ├── scripts/        # build.mjs (zero-bundler Node TS strip), typecheck.mjs, lint.mjs
│   ├── wrangler.jsonc  # Cloudflare Workers Static Assets + API reverse proxy config
│   └── worker.js       # Routes / -> landing.html, /app/* -> index.html, /api/* -> API_ORIGIN
├── supabase/           # config.jsonc + migrations/ (001_meridix_rls + 002_meridix_billing_and_perps)
├── infra/              # docker-compose.local.yml (<1.1GB RAM), docker-compose.prod.yml, Caddyfile, deploy-pakaicloud.sh
├── tests/              # test_cycle_alpha_v22, test_hl_perps_guards, test_rbac_and_billing, test_supabase_store, test_meridix_platform
└── reports/            # backtest_v22_cycle_alpha_vs_v21.md, backtest_v21_dual_mode_2027_5jt.md
```

---

## 6. Verification & Run Commands (Rules for AI Agents)

1. **Start Local Server:** `uvicorn src.api.main:app --host 127.0.0.1 --port 8000` (boots `< 2s` with background warmup; open `http://127.0.0.1:8000/` for Landing Page and `/app` for Dashboard).
2. **Run Python Quality & Tests (Offline-Safe):**
   ```bash
   ruff check src vendor tests
   TWELVEDATA_API_KEY="" FRED_API_KEY="" pytest -q tests/test_cycle_alpha_v22.py tests/test_meridix_platform.py tests/test_rbac_and_billing.py tests/test_hl_perps_guards.py tests/test_supabase_store.py
   ```
3. **Run Dashboard Build, Typecheck, Lint & Tests:**
   ```bash
   npm --prefix dashboard run build && npm --prefix dashboard run typecheck && npm --prefix dashboard run lint && npm --prefix dashboard run test
   ```
4. **Run V22 vs V21 Backtest Ablation:**
   ```bash
   TWELVEDATA_API_KEY="" FRED_API_KEY="" python3 -m src.portfolio.v22_cycle_enhanced_2027
   ```
5. **Non-Negotiable Safety Rules:**
   - **NEVER** commit `.env`, `data/*.sqlite3`, `data/parquet/`, `supabase/.temp/`, or `dashboard/dist/`.
   - **NEVER** expose `SUPABASE_SECRET_KEY`, `MERIDIX_MASTER_KEY`, or internal strategy/indicator names (`ICT_LIQ_HUNT_OB`, `4H_LT_SUPERTREND_MFI_EMA20`, learned weights) on non-admin UI screens (enforce **RBAC IP Shield**).
   - **NEVER** write high-frequency OHLCV/tick bars to Supabase Free Plan (keep market bars in local Parquet/SQLite; mirror only the 8 whitelisted control-plane tables via `SupabaseFreePlanClient`).

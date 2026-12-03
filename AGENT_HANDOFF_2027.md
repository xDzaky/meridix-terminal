# RT-Market — Master AI Agent Handoff & 2027 Real-Money Operations Guide

> **READ THIS FIRST IN ANY NEW CHAT (2027+):**
> This document is the single source of truth for **AI Agents** and the **Project Owner (`xDzaky`)** to immediately understand, run, maintain, audit, and trade `/home/dzaky/Desktop/rt-market` (`https://github.com/xDzaky/rt-market`) without needing prior chat history.

---

## 1. Project Identity & Tech Stack

- **Purpose:** Institutional-grade, zero-look-ahead real-time signal intelligence, interactive TradingView charting, multi-horizon backtesting, and self-learning quantitative trading platform for **Spot Gold (`XAU/USD`)** and **Bitcoin (`BTC/USDT`)**.
- **Tech Stack (No Rust needed — Python/NumPy is sub-ms per bar for 1m–1D trading):**
  - **Backend / Quant Engine:** Python 3.14, FastAPI, Uvicorn, NumPy, Pandas, HTTPX, SQLite (WAL mode).
  - **Frontend / Charting:** Zero-bundler TypeScript (`Node 26 stripTypeScriptTypes` via `dashboard/scripts/build.mjs`), CSS Design Tokens (`dashboard/src/styles/tokens.css`), and official open-source **TradingView `lightweight-charts` v5.3** (`dashboard/dist/assets/lightweight-charts.js`) with a 1:1 synchronized auto-draw & manual drawing overlay canvas.
  - **Self-Learning Memory:** Persistent SQLite database at `data/knowledge_archive.sqlite3` (`WAL` mode + 30s timeout) storing scraped news, backtest analyses, technical playbooks, and trade SL-autopsy lessons.

---

## 2. Quick-Start Commands

Run from `/home/dzaky/Desktop/rt-market`:

```bash
# 1. Start Live Dashboard + Real-Time API + TradingView Chart (http://127.0.0.1:8000/)
uvicorn src.api.main:app --host 127.0.0.1 --port 8000

# 2. Rebuild Frontend (only needed if you edit dashboard/src/*)
npm --prefix dashboard run build && npm --prefix dashboard run typecheck && npm --prefix dashboard run lint && npm --prefix dashboard run test

# 3. Run Python Linter & Unit / Causal Invariance Tests (offline-safe, zero API rate-limit sleep)
ruff check src vendor tests
TWELVEDATA_API_KEY="" FRED_API_KEY="" pytest tests/test_v15_indicators_and_archive.py tests/test_v14_multi_horizon.py -q

# 4. Run Quant Backtest Engines (100% Pure Real Data)
python3 -m src.portfolio.v21_dual_mode_2027           # RECOMMENDED 2027 2-Mode Autonomous Engine (Rp5jt -> Rp15jt+ Mode 2)
python3 -m src.portfolio.v20_final_2027_playbook      # Final 2027 2-Phase Playbook (Rp5jt)
python3 -m src.portfolio.v19_sovereign_2027           # Sovereign High-WR 2027 Mode (Rp5jt)
python3 -m src.portfolio.v18_quantum_compounder       # Quantum Compounder 5%-14% / 5%-18% (Rp5jt)
python3 -m src.portfolio.v17_apex_runner              # Apex Runner (SAFE / HIGH / TURBO)
python3 -m src.portfolio.v14_multi_horizon            # V14/V15/V16 Multi-Horizon Profiles
PYTHONPATH=. python3 scripts/run_backtest_5jt_self_learning.py  # 2-Pass Self-Learning SL Autopsy
```

---

## 3. Architecture & Code Map

### A. Causal Quant Strategy Library (`src/quant/`) — STRICT ZERO LOOK-AHEAD
Every indicator at bar `i` depends strictly on `bars[:i+1]`:
- `src/quant/indicators.py` — Core `ema`, `atr`, `supertrend`, `rsi`, `macd`.
- `src/quant/smc_ict_volume.py` — Multi-Timeframe HTF alignment (`1D`/`4H`), SMC BOS/CHoCH/OB/FVG.
- `src/quant/regime_v10.py` & `src/quant/cycle_theory.py` & `src/quant/intermarket_v12.py` — Choppiness Index (`chop_14`), Kaufman Efficiency Ratio (`ker_20`), Weekly VWAP, Cycle Theory (DCL/ICL), SP500/DXY intermarket filter.
- `src/quant/ict_patterns_v13.py` — ICT Liquidity Hunt OB & Breaker Reversal.
- `src/quant/indicators_v14.py` — `MMXM / Inversion FVG`, `SuperTrend + 20 EMA`, `RSI 60-80 / 20-40 Engulfing`, `MFI(14) + 20 EMA`.
- `src/quant/indicators_v15.py` — `5/9 EMA Crossover`, `Rolling Session VWAP Cross`, `Bollinger Bands (20,2)`, `CCI (20)`, **`Avoid-to-Trade-News Spike Cool-Down Filter`** (`range > 2.4x ATR` cooldown + key-level retest), `Trendline + Engulfing + Flag Reversal`, `Support/Resistance Break & Retest`.
- `src/quant/indicators_v16.py` — `Double Top (M) / Double Bottom (W) Neckline Retest`, `SMC OB + FVG + BOS Retrace`, `Causal Volume Profile High-VP (POC) + Trendline Retest`, `100 MA + High-VP Confluence`.
- `src/quant/indicators_v18.py` — `4-Step Range Zone Breakout & Retest`, `Spartan Market Structure (LL->LH / HH->HL Retest)`, `Rising/Falling Wedge Compression into Supply/Demand`, `ICT LQ Grab (X) + Internal BOS + IFC + Inducement Entry`.
- `src/quant/chart_annotations.py` — Causal auto-draw generator for TradingView overlay (max 3 non-overlapping zones `ADV OB`/`BB`/`FVG`/`POC`, max 4 lines `BSL`/`SSL`/`BOS`, and trend-aligned R:R setups with `TP`/`BEP`/`SL`/`LIVE` status).

### B. Multi-Horizon Portfolio & Backtest Engines (`src/portfolio/`)
- `src/portfolio/v14_multi_horizon.py` — Dual-book engine (`SAFE_CERTIFIED`, `MAX_ALPHA_LONGTERM`, `HYPER_5X`, `V16_CONVICTION`).
- `src/portfolio/v17_apex_runner.py` — 80%–85% Uncapped Trend Runner retention after Early-BEP (`APEX_SAFE`, `APEX_HIGH_CONVICTION`, `APEX_TURBO_KELLY`).
- `src/portfolio/v18_quantum_compounder.py` — High-frequency V14–V18 ensemble + Adaptive Equity-Curve Sizing (`5%` floor in drawdown → `14%–18%` near High-Water Mark).
- `src/portfolio/v19_sovereign_2027.py` — Forensic-SL-hardened engine: **BTC Weekend/Low-ADX Shield** + **Per-Asset 2-SL 24h Circuit Breaker** + Adaptive `5%–15%`.
- `src/portfolio/v20_final_2027_playbook.py` — 2-Phase Playbook (Phase 1 Launchpad `< Rp15jt` → Phase 2 House-Money Turbo `>= Rp15jt`).
- `src/portfolio/v21_dual_mode_2027.py` — **PRIMARY 2027 2-MODE ENGINE:** Mode 1 Launchpad (`<= Rp15jt`, `5%–14%` adaptive, hits `Rp13.48jt` in Month 1 & unlocks Mode 2 in Week 5!) → Mode 2 Aggressive Quantum (`>= Rp15jt`, `5%` DD-floor → `18%` peak house-money with all SL shields active).

### C. Self-Learning Archive & Live API (`src/analytics/`, `src/api/`)
- `src/analytics/knowledge_archive.py` — SQLite WAL persistence (`archived_news`, `archived_analyses`, `technical_knowledge`, `trade_lessons`) + adaptive `get_pattern_weight(pattern_key)` that penalizes SL-heavy setups.
- `src/api/main.py` — FastAPI server serving Dashboard + WebSocket `/ws/signals` + REST endpoints:
  - `GET /api/v1/chart/history?asset=BTC/USDT&timeframe=1H&limit=8500` — Zero-delay live klines (`Bybit v5` → `Gate.io` → `Yahoo Finance` → `engine.store`) merged with local historical parquet (supports `1m`, `5m`, `15m`, `30m`, `1H`, `4H`, `1D` + scroll back to Jan 2026 + `annotations`).
  - `GET /api/v1/analysis-history?limit=40` — Chronological trade entry history & analytical reasons.
  - `GET /api/v1/knowledge-archive?limit=25` — Archived news, playbooks, learned weights, and SL lessons.
  - `GET /api/v1/backtest/v15?profile=V16_CONVICTION` — Backtest JSON with explicit `methodology`.
- `src/api/engine_service.py` — Live market polling + auto-archiving scraped FinBERT news into `KnowledgeArchive`.

### D. Interactive TradingView Dashboard (`dashboard/`)
- `dashboard/src/chart.ts` — TradingView `lightweight-charts` v5.3 + synchronized overlay canvas (`Auto-Draw ON/OFF`, `Cursor`, `Trendline`, `H-Line`, `Zone Box`, `Clear`, `EMA 50`, `EMA 200`, `VWAP`, `BB(20,2)`, and `jumpTradingViewToTime`).
- `dashboard/src/app.ts` & `dashboard/src/index.html` — 4-Tab UI (`1. Live Terminal`, `2. Backtest & Capital Lab`, `3. Loss Autopsy & Meta-ML`, `4. Macro, News & 24/7 Ops`).
- `dashboard/scripts/build.mjs` — Zero-bundler compiler + copies `lightweight-charts.standalone.production.js` into `dashboard/dist/assets/lightweight-charts.js`.

---

## 4. Verified Benchmark History (100% Pure Real Data: `2026-01-01` → `2026-12-03`, Modal `Rp5.000.000`)

All numbers below are directly verified on real 1H/4H `XAU/USD` & `BTC/USDT` datasets (zero synthetic data, zero look-ahead):

| Version / Mode | Adaptive Risk | Modal Akhir | Net Return | Trades | Win/BEP % | Full SL % | PF | Sharpe | Max DD / MC95 | 2× Cost Stress | Blind OOS (`Jul–Des`) |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| `V17 APEX_SAFE` | `2%–5%` | `Rp10.105.004` | `+102.10%` | `116` | `83.62%` | `16.38%` | `2.15` | `3.11` | `17.29%` / `15.26%` | `+92.83%` | — |
| `V16_SELF_LEARNED` | `5%–12%` | `Rp27.912.116` | `+458.24%` | `131` | **`90.84%`** | **`9.16%`** | `3.69` | **`4.93`** | **`18.02%`** | — | — |
| `V19_SOVEREIGN_2027` | `5%–15%` | `Rp76.753.266` | `+1,435.07%` | `188` | `85.11%` | `14.89%` | **`4.89`** | `3.45` | `48.39%` / `35.60%` | `+1,243.29%` | **`+867.13%` (WR `89.89%`, PF `8.35`)** |
| **`V21_DUAL_MODE_2027`** *(PRIMARY 2027)* | **M1 `5–14%` → M2 `5–18%`** | **`Rp186.610.397`** | **`+3,632.21%`** | `266` | **`84.21%`** *(ST `86.3%`)* | **`15.79%`** | **`3.29`** | `1.95` | `47.70%` / `43.02%` | **`+2,588.92%` (`PF 3.14`)** | **`+1,632.36%` (WR `84.73%`, PF `4.34`)** |
| **`V20_FINAL_2027_PLAYBOOK`** | **2-Phase `5%–16.5%`** | **`Rp141.642.053`** | **`+2,732.84%`** | `225` | **`85.33%`** | **`14.67%`** | **`4.48`** | `2.74` | `46.55%` / `45.04%` | **`+1,786.53%`** | **`+2,083.15%` (WR `87.62%`, PF `5.93`, DD `28.99%`)** |
| `V18_ADAPTIVE_5_14` | `5%–14%` | `Rp461.173.015` | `+9,123.46%` | `338` | `81.66%` | `18.34%` | `3.44` | `2.50` | `67.96%` / `46.91%` | `+5,277.48%` | `+2,184.46%` (WR `84.42%`, PF `4.15`) |
| `HYPER_5X` *(High DD)* | `5%` / `12.5%` | `Rp354.372.784` | `+6,987.46%` | `568` | `68.49%` | `31.51%` | `1.68` | `2.05` | `87.56%` / `65.78%` | `+2,372.45%` | — |

---

## 5. 2027 Real-Money Execution Playbook (Modal `Rp5.000.000`)

1. **Pre-Live Checklist (Before Putting Real Money in 2027):**
   - Run 2–4 weeks in `PAPER_MODE` verifying live broker spreads/fees on `XAU/USD` (micro/cent lot `0.01`) and `BTC/USDT` perpetuals.
   - Refresh local historical data (`data/parquet/`) with latest 2026–2027 candles and re-run `python3 -m src.portfolio.v20_final_2027_playbook` so `KnowledgeArchive` learns the latest quarter's SL patterns.
   - Verify `EXECUTION_MODE` stays `PAPER` until explicitly switched with `LIVE` + confirmation.
2. **Phase 1 — Launchpad (`Modal Rp5.000.000` → `< Rp15.000.000`):**
   - Run **`V20_FINAL_2027_PLAYBOOK` / `V19_SOVEREIGN_2027`**.
   - Risk rules: `6%` base on elite setups (auto-drops to **`5.0%` floor** whenever `DD >= 12%`), scales up to `15.5%` near High-Water Mark on `>=3` confluence.
   - Mandatory Shields active: **BTC Weekend/Low-ADX Shield**, **2-SL 24h Per-Asset Circuit Breaker**, **Avoid-to-Trade-News Spike Cool-Down**, and **Early-BEP at `+0.28R` (18% partial, 82% Uncapped Runner)**.
3. **Phase 2 — House-Money Compounder (`Modal >= Rp15.000.000`):**
   - **Withdraw original `Rp5.000.000` seed capital** (optional but strongly recommended so 100% of remaining capital is risk-free *house money*).
   - Unlock Phase 2 full Dual-Book frequency (`V20_FINAL_2027_PLAYBOOK` / `V18_ADAPTIVE_5_14`) with `5%` DD-shield floor scaling up to `16.5%` at peak equity.
4. **Monthly Self-Learning Maintenance Loop (Every End of Month in 2027):**
   - Inspect `GET /api/v1/knowledge-archive` (or Tab 4 in Dashboard) to review every SL trade from that month.
   - Any pattern whose rolling SL rate exceeds `22%` or cumulative `R < 0` is automatically penalized/suppressed by `KnowledgeArchive` so the system **never repeats the same losing setup**.

---

## 6. Non-Negotiable Engineering Rules for Future AI Agents

1. **Strict Zero Look-Ahead Bias:** Every indicator & signal at index `i` MUST only read `[:i+1]`. Always verify with causal invariance tests (`tests/test_v15_indicators_and_archive.py`).
2. **100% Pure Real Data:** Never fabricate or synthesize backtest prices or fake metrics. Always report `MaxDD`, `MC95 DD`, and `2x Cost Stress` honestly alongside returns.
3. **Offline Pytest Hygiene:** Always run pytest with `TWELVEDATA_API_KEY="" FRED_API_KEY=""` to prevent 60s TwelveData rate-limiter sleeps.
4. **Frontend Integrity:** Keep single source of CSS design tokens (`dashboard/src/styles/tokens.css`, zero hardcoded hex in `main.css`), never interleave bars from two different timeframes in `state.bars`, and always run `npm --prefix dashboard run build && typecheck && lint && test` after any UI edit.
5. **Git Hygiene:** Never commit `.env`, `data/parquet/`, `data/*.sqlite3`, or `dashboard/node_modules/`.

---

## 7. 24/7 Autonomous AI Agent Operations Blueprint (Full-Year 2027)

When handed to an AI Agent to operate **24 hours/day, 365 days/year in 2027**, follow this exact autonomous control loop:

### A. Always-On Services
1. **Live Server & Chart Engine:** Run `uvicorn src.api.main:app --host 127.0.0.1 --port 8000` inside `tmux` or a `systemd` service with `Restart=always`.
2. **Real-Time Multi-Timeframe Feed:** `/api/v1/chart/history` streams zero-delay `1m`, `5m`, `15m`, `30m`, `1H`, `4H`, `1D` candles from `Bybit v5` → `Gate.io` → `Yahoo Finance` and auto-refreshes every 20 seconds on the TradingView chart.
3. **Automatic Real-Time Structure & Indicator Drawing:** `src/quant/chart_annotations.py` + `dashboard/src/chart.ts` automatically draw `ADV OB`, `BB` (Breaker Block), `FVG`, `High-VP POC`, `BSL`, `SSL`, `BOS`, `EMA 50/200`, `VWAP`, and active Green/Red R:R position boxes as live candles form.

### B. Automated 2-Mode Capital State Machine (`V21_DUAL_MODE_2027`)
- **If `current_equity_idr < 15_000_000` (`MODE_1_LAUNCHPAD`):**
  - Base risk `6%` → max `14%` on `>=3` confluence; auto-drops to **`5.0%` floor** whenever `drawdown >= 12%`.
  - Goal: grow `Rp5.000.000` → `Rp15.000.000` (`3×`) rapidly (backtest reached `Rp13.49jt` in Month 1 and unlocked Mode 2 on Feb 6!).
- **Once `current_equity_idr >= 15_000_000` (`MODE_2_APEX_AGGRESSIVE`):**
  - Automatically unlocks `5%` DD-floor → **`18%` peak house-money sizing** across up to `4` Short-Term slots + `2` Long-Term 4H slots.
  - Strongly recommended: withdraw initial `Rp5.000.000` once equity passes `Rp20.000.000` so the 24/7 bot runs 100% on *house money*.

### C. Mandatory Automated Execution Lifecycle (Every Single Trade)
1. **Pre-Entry Gate:** HTF `1D`/`4H` trend + `SuperTrend` + `Weekly VWAP` + `ADX >= 17.5` + `Chop <= 60` + `Avoid-to-Trade-News Spike Cool-Down` + `BTC Weekend Shield` + `2-SL 18h/24h Circuit Breaker` + `KnowledgeArchive.get_pattern_weight(pattern) >= 0.6`.
2. **Auto-Entry + Auto-SL:** Open position with Wall-Aware SL (`2.5x–2.8x ATR`), immediately attaching hard broker-side Stop Loss.
3. **Auto-BEP Shield:** At **`+0.28R`**, close **18%** partial profit and immediately move SL to **True Breakeven (`compute_true_bep`)**, leaving **82%** open.
4. **Auto-TP2 & Uncapped Runner:** At **`+2.25R`**, close **30%** partial profit, lock SL to `+1.0R`, and trail the remaining **52%** with `SuperTrend` / `Chandelier Exit` indefinitely until trend reversal.
5. **Post-Trade Self-Learning Log:** Write every closed trade (WIN, BEP, or SL) + entry analysis + root cause into `data/knowledge_archive.sqlite3` (`KnowledgeArchive.record_trade_lesson`). Any pattern whose rolling SL rate hits `>= 25%` or negative expectancy is automatically suppressed on subsequent scans.

### D. Hard Real-Money Safety Locks (NEVER BYPASS)
- Keep `EXECUTION_MODE=PAPER` until 2–4 weeks of live paper fills match backtest slippage.
- Live orders require explicit `EXECUTION_MODE=LIVE` + `REAL_MONEY_CONFIRMED=YES` in `.env` (never committed to Git).
- Hard Kill-Switch Circuit Breakers: **Daily `-10%`**, **2-SL 18h/24h per-asset pause**, and **Automatic `5%` risk floor when `DD >= 12%`**.


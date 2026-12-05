# MERIDIX — Non-Custodial 24/7 Quantitative Trading & Signal Platform (`BTC` & `XAU/PAXG`)

Platform kuantitatif *real-time* dan eksekusi *non-custodial* lintas aset untuk **Bitcoin (`BTC/USDT` / `BTC-PERP`)** dan **Spot Gold (`XAU/USD` / `PAXG-PERP`)** berbasis **V23 Adaptive Shield & BEP-Gated 6x Pyramid** (`$250 → $8,437`, `+3,274.8%` BTC 2026 · Sharpe `4.49` · Max DD `29.2%` · 15s Fast Worker) di atas fondasi **V22 Multi-Repo Cycle-Alpha** (`+4,924%` FY 2026 · `86.32%` Blind OOS Win/BEP · PF `4.84`), **6-Factor Multi-Confluence + SMC/ICT Auto-Draw**, **5 Hyperliquid Perps Safety Guards**, **Hybrid Billing Gate (Subscription + 0.05% On-Chain Builder Fee)**, **Supabase PostgreSQL 17 + RLS**, serta **Neon Obsidian Landing Page (`/`) + TradingView Dashboard (`/app`)**.

> ### 🤖 Arahan Wajib untuk AI Agent (Baca Ini Terlebih Dahulu!)
> Jika kamu adalah AI Agent yang membuka repository ini di sesi/chat baru (termasuk jika akses ke commit diff GitHub terbatas), **cukup baca dokumen di repo ini sesuai urutan berikut** untuk memahami 100% arsitektur, rumus, endpoint, dan aturan keamanan proyek:
> 1. **[docs/SYSTEM_OVERVIEW_FOR_AI_AGENTS.md](docs/SYSTEM_OVERVIEW_FOR_AI_AGENTS.md)** — **Master System Snapshot** (arsitektur lengkap, routing `/` & `/app/*`, V22 Cycle-Alpha, 5 Hyperliquid Guards, semua endpoint API, peta folder, dan perintah test/verifikasi).
> 2. **[AGENT_HANDOFF_2027.md](AGENT_HANDOFF_2027.md)** — Playbook operasional 24/7 & disiplin eksekusi real money.
> 3. **[reports/backtest_v22_cycle_alpha_vs_v21.md](reports/backtest_v22_cycle_alpha_vs_v21.md)** — Bukti hasil backtest terverifikasi **V22 Multi-Repo Cycle-Alpha vs V21 Dual-Mode**.
> 4. **[docs/meridix-complete-local-to-production-blueprint.md](docs/meridix-complete-local-to-production-blueprint.md)** — Blueprint Local Testnet → Pakaicloud Production.
> 5. **[docs/meridix-landing-integration-and-dashboard-redesign-prd.md](docs/meridix-landing-integration-and-dashboard-redesign-prd.md)** — Spesifikasi Landing Page (`/`) + Neon Obsidian Dashboard (`/app/*`) + RBAC IP Shield.

---

## Dokumentasi Lengkap

| Dokumen | Isi & Cakupan |
| :--- | :--- |
| **[docs/SYSTEM_OVERVIEW_FOR_AI_AGENTS.md](docs/SYSTEM_OVERVIEW_FOR_AI_AGENTS.md)** | **Referensi utama mandiri untuk AI Agent & Developer (cukup baca file ini + README untuk paham seluruh sistem MERIDIX V22/V23 tanpa perlu akses URL/commit diff GitHub).** |
| **[reports/btc_250_mtf_backtest_2026.md](reports/btc_250_mtf_backtest_2026.md)** | **Laporan lengkap backtest BTC `$250` semua timeframe (`1D`–`5m`), Cross-TF Stacking, & V23 BEP-Gated 6x Pyramid (`$250 → $8,437`, Sharpe `4.49`, Max DD `29.2%`, 2x Stress `$7,213`).** |
| **[reports/backtest_v22_cycle_alpha_vs_v21.md](reports/backtest_v22_cycle_alpha_vs_v21.md)** | **Laporan ablasi V22 Multi-Repo Cycle-Alpha vs V21 Dual-Mode (Rp5jt → Rp251,22jt, 84.91% FY / 86.32% OOS Win/BEP, PF 4.13 / 4.84, Sharpe 2.74).** |
| **[AGENT_HANDOFF_2027.md](AGENT_HANDOFF_2027.md)** | Master AI Agent Handoff & Playbook Eksekusi 24/7 (Dual-Mode, Auto-BEP, SL Self-Learning). |
| **[docs/meridix-complete-local-to-production-blueprint.md](docs/meridix-complete-local-to-production-blueprint.md)** | Blueprint lengkap Local Testnet → Pakaicloud Production (Hybrid Billing, RBAC, 5 Hyperliquid Perps Guards, Reconciler, Supabase RLS). |
| **[docs/meridix-landing-integration-and-dashboard-redesign-prd.md](docs/meridix-landing-integration-and-dashboard-redesign-prd.md)** | Integrasi Landing Page (`/`), routing `/app/*`, Neon Obsidian UI (`#050507` + `#00E599`), dan RBAC IP Shield. |
| **[docs/meridix-final-platform-architecture-prd.md](docs/meridix-final-platform-architecture-prd.md)** | Arsitektur platform multi-user non-custodial MERIDIX (`ApproveAgent` + `ApproveBuilderFee`). |
| **[docs/USER_GUIDE_AND_ROADMAP.md](docs/USER_GUIDE_AND_ROADMAP.md)** | Panduan alur user (UI / AFK / Docker), peta fitur, sumber referensi open-source, dan SOP kalibrasi. |
| **[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)** | Arsitektur 6-Layer *event-driven*, alur data *hot/warm/cold path*, skema TimescaleDB & Redis Streams, strategi *fallback* & anti-overwrite `429`, serta isolasi keamanan. |
| **[docs/QUANT_METHODOLOGY.md](docs/QUANT_METHODOLOGY.md)** | Seluruh rumus matematika faktor (HTF EMA, SuperTrend, RSI/MACD/Divergence, TTM Squeeze, VWAP/VP, CVD/OI/Funding, FRED Net Liquidity, CFTC COT, ETF/MVRV, FinBERT Decay, Kronos), bobot komposit, *Hard Gates*, ATR Sizing, dan HRP/CVaR. |
| **[docs/API_AND_OPERATIONS.md](docs/API_AND_OPERATIONS.md)** | Referensi lengkap REST API & WebSocket `/ws/signals`, konfigurasi `.env`, panduan menjalankan lokal & Docker Compose, alur eksekusi *Signal-First*, dan notifikasi Telegram. |
| **[DESIGN.md](DESIGN.md)** | Sistem desain token tunggal (*Bullion & Satoshi Terminal*) untuk Dashboard UI yang responsif (`360 / 768 / 1280 px`) dan patuh WCAG 2.2 AA. |
| **[xau-btc-realtime-signal-prd.md](xau-btc-realtime-signal-prd.md)** | Blueprint & Product Requirements Document (PRD v1.0) sumber spesifikasi proyek. |
| **[docs/rt-market-audit-and-upgrade-plan.md](docs/rt-market-audit-and-upgrade-plan.md)** | Laporan audit forensik & spesifikasi upgrade v2 (Feed Guard, SMC, Time Machine 10.000x, Risk Firewall, & Backtest Repair). |

---

## Update Terbaru: MERIDIX V23 — Adaptive Shield & BEP-Gated 6x Pyramid (Self-Contained Logic Spec)

> **Catatan untuk AI Agent (Offline / Restricted GitHub Access):** Seluruh spesifikasi matematika, state machine, dan hasil uji V23 dirangkum lengkap di bawah ini agar dapat dipahami 100% langsung dari `README.md` tanpa perlu membuka link eksternal.

### 1. Kenapa Eksekusi Bot 24/7 (Paper & Real) Terkunci di Timeframe `1H`?
Hasil uji backtest 100% pure real data BTC/USDT (`106.509` candle `5m`, **0 gap**, 1 Jan – 5 Des 2026, modal `$250`, friksi ketat Hyperliquid Perps `0.095%/side` + spread `1 bps` + funding `0.005%/8h`):
- **`1H` adalah SATU-SATUNYA timeframe yang profit & lolos 2x Stress Test** (`PF 1.56`, `WR/BEP 87.7%`, `+62.9%` Fixed 5% / `+164.3%` Dynamic).
- **`30m` (`-29.0%`), `15m` (`-61.3%`), `5m` (`-96.9%`)** merugi karena jarak SL ATR terlalu sempit sehingga fee Perps + whipsaw memakan 30%–60% dari 1R tiap trade.
- **`1D` & `4H`** dipakai sebagai **filter arah (`HTF Bias`)**, bukan entry terpisah di BTC 2026 yang choppy. Chart `5m/15m/30m/4H/1D` tetap tersedia di UI sebagai alat analisis visual SMC/ICT Auto-Draw.

### 2. Lima Pilar Matematika V23 (`src/quant/v23_adaptive_pyramid.py`, `src/meridix/platform_store.py`, `src/api/worker.py`)
1. **Regime & Volatility Classifier (`classify_live_v23_state` / `compute_v23_regime_arrays`):**
   - Menghitung secara kausal: `atr_ratio = ATR(14) / SMA(ATR14, 100)`, `vol_z = (vol - SMA20) / STD20`, `bar_body_atr = (close - open) / ATR14`, `ADX(14)`, `CHOP(14)`, `KER(20)`.
   - **`VOL_SHOCK`:** `(vol_z >= 2.6 & |bar_body_atr| >= 1.60)` atau `(atr_ratio >= 1.95 & |bar_body_atr| >= 1.35)` → **blokir total entry baru**.
   - **`SUPER_TREND`:** `ADX >= 26 & CHOP <= 48 & KER >= 0.30` → izinkan penuh **6x Pyramid** + uncapped runner.
   - **`SIDEWAYS`:** `CHOP >= 54` atau `ADX < 20` atau `KER < 0.22` → batasi maksimal **2 slot** & percepat Hard-BEP.
   - **`TRENDING`:** kondisi tren normal di antara `SIDEWAYS` dan `SUPER_TREND`.
2. **BEP-Gated 6x Pyramid (`max_slots = 6`, `max_unbep_slots = 2`):**
   - **Slot 1 & 2** boleh dibuka normal saat ada konfirmasi `1H` searah `HTF Bias`.
   - **Slot 3 hingga 6** **HANYA boleh dibuka jika jumlah posisi yang belum BEP `< 2`** (posisi sebelumnya sudah di `OPEN_BEP_SECURED`, risiko = `$0` / *house money*) dan regime bukan `VOL_SHOCK` atau `SIDEWAYS`.
   - Mencegah risiko *simultaneous 6-SL wipeout* saat terjadi flash-crash mendadak.
3. **Smart Two-Stage Adaptive BEP (Immediate Hard-BEP vs Delayed Retest Buffer):**
   - Saat harga mencapai **`+0.28R`** (`TP1`, ambil partial `18%`, sisakan `82%` runner):
     - **Retest Sehat (`TRENDING`/`SUPER_TREND`, `atr_ratio < 1.35`, `vol_z < 1.8`, `side * moss_sig >= 0.15`, bukan shock):** pindah ke state `OPEN_RETEST_BUFFER` dan geser SL ke **`-0.30R`** (pangkas risiko 70% sambil memberi ruang napas jika chart *sideways/retest* dulu di area entry sebelum terbang ke TP2).
     - **Volatilitas Tinggi / `SIDEWAYS` / `VOL_SHOCK` / Adverse Flow:** langsung pindah ke `OPEN_BEP_SECURED` (**Immediate True BEP** di harga entry).
   - State `OPEN_RETEST_BUFFER` otomatis dipromosikan ke **`OPEN_BEP_SECURED`** (True BEP) segera saat harga menyentuh **`+0.55R`** ATAU muncul tanda peringatan (`is_adverse_shock`, `SIDEWAYS/VOL_SHOCK`, atau `side * moss_sig < 0`).
4. **Flash-Crash & Adverse Volume-Shock Shield:**
   - `is_adverse_shock`: `(vol_z >= 2.3 & side * bar_body_atr <= -1.25)` atau `(side * bar_body_atr <= -2.15)` atau wick burst `>= 1.8× ATR` dengan `vol_z >= 3.0`.
   - Jika posisi belum BEP dan sedang minus (`unreal_r < -0.15`): eksekusi langsung **`FLASH_SHOCK_CUT`** sebelum menyentuh full `-1.0R` SL.
   - Jika posisi sudah profit (`unreal_r >= +0.45R`): eksekusi **`FLASH_PROFIT_LOCK`** (kunci 55% profit berjalan ke `current_sl` & set `OPEN_BEP_SECURED`) agar tumpukan 4–6 posisi terlindungi dari flash wick.
5. **Fast 15-Second Worker Loop (`src/api/worker.py`):**
   - Evaluasi harga live, regime V23, Moss 5-Pillar, SMC `1H [LIVE]` setup, Adaptive BEP, dan Flash-Crash Shield setiap **15 detik** (4x lebih cepat dari loop 60 detik sebelumnya) sehingga konfirmasi candle close tidak pernah tertinggal.

### 3. Ringkasan Backtest Terverifikasi V23 vs V22 (`$250` BTC | 1 Jan – 5 Des 2026)

| Engine | Trades | Win/BEP % | Modal Akhir (`$250`) | Net Return | PF | Sharpe | Max DD | 2x Stress Test |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `V22 Raw 4 Slots` | 134 | 88.8% | `$8,066.00` | `+3,126.4%` | 5.02 | 3.61 | `33.5%` | `$6,551.00` (PF 4.79) |
| `V22 Raw 6 Slots` | 140 | 89.3% | `$13,977.00` | `+5,490.8%` | 5.41 | 3.14 | `33.5%` | `$11,094.00` (PF 5.21) |
| **`V23 BEP-Gated 6x (max_unbep=2)`** ⭐ | **99** | **81.8%** | **`$8,437.00`** | **`+3,274.8%`** | **4.53** | **4.49** | **`29.2%`** | **`$7,213.00` (PF 4.23)** |

---

## Alur Kerja Sistem (End-to-End Pipeline)

```mermaid
flowchart LR
    subgraph L1["Layer 1: Data Ingestion"]
        XAU["XAU/USD Feed\n(TwelveData / Yahoo GC=F)"]
        BTC["BTC/USDT Feed\n(ccxt / OKX / Yahoo BTC-USD)"]
        MACRO["FRED / ALFRED\n(DFII10, DXY, Net Liquidity)"]
        COT["CFTC COT & On-Chain\n(ETF Flows, MVRV, Netflow)"]
        NEWS["RSS News & Macro Calendar\n(FOMC, CPI, PCE, NFP)"]
    end

    subgraph L2["Layer 2: Bus & Time-Series Store"]
        BUS["Redis 7 Streams\n(In-Memory Fallback)"]
        DB["TimescaleDB / SQLite\n(Upsert Anti-Duplikat & PIT)"]
    end

    subgraph L3["Layer 3: Quant, NLP & ML Engine"]
        IND["TA-Lib / NumPy Indicators\n(EMA, SuperTrend, VWAP, Squeeze)"]
        OF["Order Flow Engine\n(VWAP/VP vs CVD/OI/Funding)"]
        NLP["FinBERT / Financial-VADER\n(6h Exponential Decay)"]
        KRONOS["Kronos K-Line Model\n(L=256 -> H=12 Forecast)"]
        SCORER["Composite Signal Scorer\n(& HTF / Blackout Hard Gates)"]
    end

    subgraph L45["Layer 4 & 5: Multi-Agent & Risk"]
        AGENT["Multi-Agent Bull vs. Bear\n(Gemini / Deterministic ±10 pts)"]
        RISK["ATR Position Sizer & skfolio HRP\n(SL, TP1/TP2/TP3 & Corr Cap)"]
    end

    subgraph L6["Layer 6: Delivery & Verification"]
        API["FastAPI REST + WS /ws/signals"]
        UI["Real-Time Operator Dashboard"]
        TG["Telegram Alert Bot"]
        BT["Zero-Lookahead Backtest Runner"]
    end

    L1 --> L2 --> L3 --> L45 --> L6
```

---

## Fitur Utama

1. **Disiplin Multi-Timeframe Top-Down:** Bias arah utama dikunci oleh `1W` (40%) dan `1D` (60%) memakai `EMA 50/200`, sementara eksekusi taktis dikonfirmasi oleh `SuperTrend(10,3)` pada `4H` dan momentum pada `1H`/`15m`. Khusus `XAU/USD`, bobot likuiditas tertinggi difokuskan pada **London–New York Overlap (`12:00–16:00 UTC`)**.
2. **Macro Event Blackout Shield (Hard Gate):** Otomatis mengaktifkan `BLACKOUT_MODE = True` dan menahan sinyal ke `NEUTRAL` pada jendela **`[t_event - 30m, t_event + 15m]`** di sekitar rilis makro berdampak tinggi (`FOMC`, `CPI`, `Core PCE`, `NFP`).
3. **Analisis Lintas Aset Spesifik Domain:**
   * **Gold (`XAU/USD`):** 10Y Real Yield (`DFII10`), Broad USD (`DTWEXBGS`), CFTC Managed Money 52-week Percentile (dengan proteksi *crowded* `> 0.90`), Session Anchored VWAP, OBV, dan Volume Profile (`POC/VAH/VAL`).
   * **Bitcoin (`BTC/USDT`):** Spot ETF 5-day Z-Score, MVRV Z-Score, Exchange Netflow 7-day, US Net Liquidity (`WALCL - WTREGEN - RRPONTSYD`), Taker CVD, Open Interest regime, dan 30-day Funding Rate Z-Score crowding filter.
4. **ATR Risk Ladder & Cross-Asset Correlation Cap:**
   * Stop-Loss adaptif (`1.5× ATR` XAU standar / `2.0× ATR` XAU volatilitas NY & BTC).
   * Target bertahap dengan rasio *blended* `R:R = 1:2.20` (`TP1 40% -> Breakeven`, `TP2 40%`, `TP3 20% trailing SuperTrend`).
   * Otomatis memangkas risiko per posisi sebesar **30%** apabila korelasi 30-hari $\rho_{30}(\text{XAU}, \text{BTC}) > 0.65$ dan kedua aset searah, dilengkapi bobot **Hierarchical Risk Parity (HRP)** dan **95% CVaR**.
5. **Multi-Agent Synthesis (TradingAgents Pattern):** Hanya dipicu bila $|S_{\text{total}}| \ge 35$ atau terjadi *regime flip*/*volatility spike* $> 2\sigma$. Output dibatasi $\pm 10$ poin dan **tidak pernah bisa mem-bypass** `BLACKOUT_MODE` atau `HTF Hard Gate`.
6. **Zero Look-Ahead Backtest & Research-to-Live Parity:** Menggunakan kelas `CompositeSignalScorer` dan `ATRPositionSizer` yang identik 100% dengan mesin live, mengevaluasi **Sharpe Ratio, Sortino Ratio, Max Drawdown, Win Rate, Profit Factor, RankIC, dan ICIR**.
7. **Signal-First Real-Time Dashboard:** Antarmuka terminal gelap kontras tinggi dengan grafik candlestick + overlay `EMA 50/200`, `SuperTrend`, `VWAP`, dan garis `SL/TP1/TP2`, streaming langsung lewat WebSocket `/ws/signals`.

---

## Struktur Direktori

```text
rt-market/
├── config/                    # assets.yaml, weights.yaml, rss_feeds.yaml
├── docs/                      # ARCHITECTURE.md, QUANT_METHODOLOGY.md, API_AND_OPERATIONS.md
├── migrations/                # 001_init_timescaledb.{up,down}.sql
├── vendor/kronos/             # Adapter tokenizer & forecaster K-line Kronos (L=256 -> H=12)
├── src/
│   ├── core/                  # schemas.py, config.py, ratelimit.py, feed_guard.py, redis_bus.py, db.py
│   ├── ingestion/             # xau_stream, btc_stream, btc_backfill, yahoo_feed, macro_fred, cot_cftc, onchain_btc, news_calendar
│   ├── quant/                 # v23_adaptive_pyramid, cycle_alpha_v22, indicators, levels, smc, orderflow, sentiment_finbert, kronos_predictor, timemachine, signal_scorer
│   ├── meridix/               # platform_store (V23 6x paper manager), crypto_vault, billing_guard, hl_perps_guards, fanout_executor, reconciler, supabase_store
│   ├── agents/                # graph.py (Bull/Bear Debate), prompts.py, tools.py (sandboxed reader)
│   ├── risk/                  # position_sizer.py (ATR ladder), portfolio_skfolio.py (HRP & CVaR), firewall.py
│   ├── backtest/              # nautilus_runner.py (causal bar-by-bar backtest), diagnostics.py (RankIC ablation)
│   └── api/                   # main.py (FastAPI + WS), engine_service.py, autopilot.py (AFK), worker.py, notifier_telegram.py
├── dashboard/                 # TypeScript + CSS Design Tokens UI + build/lint/typecheck/test scripts
├── tests/                     # test_indicators, test_signal_scorer, test_no_lookahead, test_api_and_e2e
├── docker-compose.yml         # Redis 7 + TimescaleDB + API + Worker + Dashboard
├── pyproject.toml             # Dependensi Python 3.11+ & konfigurasi pytest/ruff
└── .env.example               # Template kredensial (JANGAN pernah commit .env!)
```

---

## Quickstart

### 1. Konfigurasi Environment
```bash
cp .env.example .env
# Isi minimal TWELVEDATA_API_KEY (gratis) dan FRED_API_KEY (gratis) untuk data XAU & Makro live.
# Opsional: GEMINI_API_KEY, TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID, CRYPTOQUANT_API_KEY.
```

### 2. Build Dashboard & Jalankan Server Lokal
```bash
# Build bundle produksi dashboard (dashboard/dist/)
npm --prefix dashboard run build

# Jalankan FastAPI REST + WebSocket + Dashboard di http://localhost:8000
uvicorn src.api.main:app --host 0.0.0.0 --port 8000
```
*(Mode AFK / Unattended Paper-Trading 4–5 Jam):*
```bash
# Menjalankan loop otonom 15m selama 5 jam (completed-bar only, rate-limited, SQLite PaperJournal + laporan Markdown)
python3 -m src.api.autopilot --hours 5 --timeframe 15m --poll 45
```
*(Opsional)* Jalankan worker evaluasi berkala ringan di terminal terpisah:
```bash
python3 -m src.api.worker
```

### 3. Jalankan Stack Penuh dengan Docker Compose
```bash
docker compose up -d --build
```
* **Dashboard UI:** `http://localhost:8000` (atau `http://localhost:3000` di Docker)
* **Swagger OpenAPI Docs:** `http://localhost:8000/docs`
* **Live WebSocket Stream:** `ws://localhost:8000/ws/signals`

### 4. Jalankan Pengujian, Linter & Coverage
```bash
ruff check src vendor tests
pytest tests --cov=src --cov=vendor --cov-report=term-missing
npm --prefix dashboard run typecheck && npm --prefix dashboard run lint && npm --prefix dashboard test
```

---

## Catatan Keamanan & Operasional
* **Jangan pernah meng-commit `.env`** (sudah tercantum di `.gitignore`). Logger `httpx`/`httpcore` secara otomatis dibungkam ke level `WARNING` agar parameter `apikey` / `api_key` tidak tercetak di log terminal.
* **Perlindungan Rate-Limit TwelveData:** `engine_service.py` menyimpan *freshness TTL* per timeframe di penyimpanan time-series sehingga proses `uvicorn` dan `worker` tidak menabrak batas 8 request/menit paket gratis dan tidak pernah menimpa candle live dengan data *fallback* saat terjadi `HTTP 429`.
* **Mode Default `signal_only`:** Sistem hanya menerbitkan sinyal & rencana risiko (*Human-in-the-Loop*); tidak ada order otomatis yang dikirim ke bursa/broker tanpa integrasi eksekusi terpisah yang diotorisasi eksplisit.

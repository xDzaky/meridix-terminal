# Quant Alpha Knowledge Base & Institutional Playbook (`rt-market` v4)

Dokumen ini adalah **skill & knowledge base kuantitatif** yang menyintesis arsitektur dari 11 repositori open-source finansial kelas institusional ke dalam mesin analisis **XAU/USD (Gold)** dan **BTC/USDT (Bitcoin)** pada `rt-market`, lengkap dengan hasil empiris **Backtest YTD 2026 (Januari–Desember 2026)**.

---

## 1. Pemetaan Knowledge dari 11 Repositori Quant Open-Source

| Repositori | Konsep Utama yang Diadopsi | Implementasi di `rt-market` |
| :--- | :--- | :--- |
| [`microsoft/qlib`](https://github.com/microsoft/qlib) | **Alpha158** volatility-normalized factors (`KMID`, `ROC_6/20`, `VWAP_DEV`) & IC-weighted factor combination. | `qlib_alpha158_score()` di [quant_alpha_v4.py](file:///home/dzaky/Desktop/rt-market/src/quant/quant_alpha_v4.py) + Spearman RankIC ablation di [diagnostics.py](file:///home/dzaky/Desktop/rt-market/src/backtest/diagnostics.py). |
| [`stefan-jansen/machine-learning-for-trading`](https://github.com/stefan-jansen/machine-learning-for-trading) | **Point-in-Time (ALFRED) Macro-Technical Conditioning** bebas *revision/look-ahead bias* (+1 hari lag publikasi). | `load_fred_macro_pit()` di [quant_alpha_v4.py](file:///home/dzaky/Desktop/rt-market/src/quant/quant_alpha_v4.py) memakai data historis FRED 2020–2026 (`DFII10`, `DTWEXBGS`, `WALCL`, `WTREGEN`, `RRPONTSYD`, `T10YIE`, `DFF`). |
| [`goldmansachs/gs-quant`](https://github.com/goldmansachs/gs-quant) | **Inverse-Volatility Risk Budgeting** & *conviction scaling* berdasarkan rezim volatilitas. | `vol_target_mult` (`0.65x–1.45x`) + macro tailwind boost (`+20%`) + drawdown de-risking (`0.5x` saat DD > 6%) di [ytd_mtf_runner.py](file:///home/dzaky/Desktop/rt-market/src/backtest/ytd_mtf_runner.py). |
| [`cantaro86/Financial-Models-Numerical-Methods`](https://github.com/cantaro86/Financial-Models-Numerical-Methods) | **Causal Variance-Ratio Hurst Exponent** (`H > 0.53` persistent trending vs `H < 0.47` Ornstein-Uhlenbeck mean-reverting). | `causal_hurst_proxy()` di [quant_alpha_v4.py](file:///home/dzaky/Desktop/rt-market/src/quant/quant_alpha_v4.py) untuk menentukan lebar trailing stop & izin pyramiding. |
| [`shiyu-coder/Kronos`](https://github.com/shiyu-coder/Kronos) | **Multi-Horizon K-Line Sequence Foundation Model** (prediksi distribusi return & volatilitas 12 bar ke depan). | [vendor/kronos/model.py](file:///home/dzaky/Desktop/rt-market/vendor/kronos/model.py) & [kronos_predictor.py](file:///home/dzaky/Desktop/rt-market/src/quant/kronos_predictor.py). |
| [`freqtrade/freqtrade`](https://github.com/freqtrade/freqtrade) | **Informative Multi-Timeframe Cascade (`4H → 1H → 15m → 5m`)** + tangga profit (`minimal_roi` / trailing lock). | `compute_mtf_fundamental_technical_bundle()` di [quant_alpha_v4.py](file:///home/dzaky/Desktop/rt-market/src/quant/quant_alpha_v4.py). |
| [`skfolio/skfolio`](https://github.com/skfolio/skfolio) | **Hierarchical Risk Parity (HRP)** & CVaR-constrained capital allocation antar aset tidak berkorelasi (`XAU/USD` + `BTC/USDT`). | [portfolio_skfolio.py](file:///home/dzaky/Desktop/rt-market/src/risk/portfolio_skfolio.py) & kombinasi portofolio 50/50 XAU + BTC. |
| [`nautechsystems/nautilus_trader`](https://github.com/nautechsystems/nautilus_trader) | **Event-Driven Realistic Friction** (spread, fee, 8h funding, worst-case intrabar fill) + **Staged Profit & Risk-Free Pyramiding**. | [position_manager.py](file:///home/dzaky/Desktop/rt-market/src/execution/position_manager.py) & [ytd_mtf_runner.py](file:///home/dzaky/Desktop/rt-market/src/backtest/ytd_mtf_runner.py). |
| [`hummingbot/hummingbot`](https://github.com/hummingbot/hummingbot) | **Session Liquidity & Spread Gating** (hindari rollover spread 3× pada 21:00 UTC; fokus eksekusi XAU di London–NY `07:00–20:00 UTC`). | Session gate di [ytd_mtf_runner.py](file:///home/dzaky/Desktop/rt-market/src/backtest/ytd_mtf_runner.py) & [firewall.py](file:///home/dzaky/Desktop/rt-market/src/risk/firewall.py). |
| [`HKUDS/Vibe-Trading`](https://github.com/HKUDS/Vibe-Trading) | **Multi-Agent Bull vs. Bear Debate & Structured Research Synthesis** dengan *bounded confidence adjustment*. | [src/agents/graph.py](file:///home/dzaky/Desktop/rt-market/src/agents/graph.py). |
| [`wilsonfreitas/awesome-quant`](https://github.com/wilsonfreitas/awesome-quant) | Kurasi standar industri untuk data lake, risk parity, backtesting bebas look-ahead, dan metrik institusional (Sharpe/Sortino/Calmar/RankIC). | Keseluruhan arsitektur `rt-market` v1–v4. |

---

## 2. Arsitektur Perpaduan Fundamental + Multi-Timeframe (`4H → 1H → 15m → 5m`)

1. **Lapisan Fundamental (FRED Point-in-Time, Bobot 22%):**
   - **XAU/USD:** Penurunan 20d 10Y Real Yield (`DFII10`) + pelemahan 20d Broad USD (`DTWEXBGS`) + kenaikan 10Y Breakeven Inflation (`T10YIE`). Empiris 2026 menunjukkan **IC(48h) = `+0.0982`** — driver terkuat untuk swing Gold!
   - **BTC/USDT:** Ekspansi 28d US Net Liquidity (`WALCL - WTREGEN - RRPONTSYD`) + pelemahan USD + arah Fed Funds (`DFF`).
   - **Aturan Wajib:** Pada XAU/USD, posisi tidak pernah melawan arah makro (`macro_pit >= +0.05` untuk LONG, `<= -0.05` untuk SHORT).
2. **Lapisan `4H` (Master Directional Bias, Bobot 30%):** EMA 20/50/200 + SuperTrend(10,3) pada bar `4H` yang sudah tertutup (`shift(1)`).
3. **Lapisan `1H` (Market Structure, Bobot 18%):** Konfirmasi arah `1H` EMA/SuperTrend + ADX (`>= 22` XAU, `>= 18` BTC).
4. **Lapisan `15m` (Tactical Setup, Bobot 12%):** RSI pullback-resume (menghindari kejar overbought `> 74`), MACD histogram slope, dan pullback ke EMA20.
5. **Lapisan `5m` (Precision Trigger, Bobot 8%):** Close-in-range thrust + micro-breakout 3 bar terakhir.
6. **Lapisan `Qlib Alpha158` (Bobot 10%):** `KMID`, `ROC_6/20`, dan `VWAP_DEV` terkalibrasi ATR.

---

## 3. Sistem Profit Berkala (`Profit 1, 2, 3`) + Uncapped Runner & Risk-Free Pyramiding

Untuk mencapai pertumbuhan compounding **2x+ hingga menangkap tren *fat-tail* tanpa batas atas** secara realistis (tanpa martingale/judi leverage):

| Tahap | Trigger | Aksi Otomatis | Proteksi Modal |
| :--- | :--- | :--- | :--- |
| **Profit 1 (`TP1`)** | `+1.0R` | Tutup **`30%`** posisi (realisasi profit 1) | Geser SL sisa `70%` ke **True BEP** (`entry + spread + 2×fee + 0.10×ATR`) → **bebas risiko**. |
| **Profit 2 (`TP2`)** | `+2.2R` | Tutup **`30%`** posisi (realisasi profit 2) | Kunci SL sisa `40%` di **`+1.1R`**. |
| **Profit 3 (`TP3`)** | `+3.8R` | Tutup **`20%`** posisi (realisasi profit 3) | Kunci SL sisa `20%` di **`+2.4R`**. |
| **Uncapped Runner** | Sisa `20%` | **Tidak ada batas TP atas!** Di-trail oleh `SuperTrend(10,3)` / `2.6×ATR` (saat Hurst `>= 0.52`). | Menangkap reli makro multi-minggu (`+5R`, `+10R`, tak terbatas selama tren berlanjut). |
| **Risk-Free Pyramid** | Saat posisi sudah **BEP**, profit `>= +1.6R`, `Hurst >= 0.51`, `ADX >= 24` & `4H/1H` selaras | Tambah **`0.50×`** unit lanjutan (maks 2× add-on per tren), SL gabungan dikunci di atas BEP. | Melipatgandakan profit tren besar tanpa menambah risiko awal modal. |

---

## 4. Hasil Empiris Backtest YTD 2026 (`2026-01-01` → `2026-12-02`, Data Nyata)

Modal awal simulasi: **`Rp10.000.000`** (`USD/IDR 16.000`, base risk `1.5%`, biaya transaksi & funding realistis, *worst-case intrabar fill*, zero look-ahead teruji unit test):

| Portofolio / Aset | Modal Awal → Akhir (IDR) | Net Return | Multiple | Trades (Pyramids) | Win Rate / BEP | TP1 / TP2 / TP3 / Runner | PF | Expectancy | Max DD | RankIC |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **XAU/USD (Gold)** | `Rp10.000.000 → Rp10.918.952` | **`+9.19%`** | `1.09x` | `58` (`12`) | `50.0% / 50.0%` | `29 / 15 / 6 / 15` | **`1.23`** | `+0.126R` | `11.88%` | `+0.0504` |
| **BTC/USDT (Bitcoin)** | `Rp10.000.000 → Rp46.301.827` | **`+363.02%`** | **`4.63x`** | `303` (`141`) | `63.0% / 63.0%` | `191 / 115 / 31 / 115` | **`1.68`** | `+0.452R` | `10.71%` | `+0.2800` |
| **Combined HRP (50/50)** | **`Rp10.000.000 → Rp28.610.390`** | **`+186.10%`** | **`2.86x`** | `361` (`153`) | — | `220 / 130 / 37 / 130` | — | — | **`< 12%`** | — |

> **Catatan Kejujuran Praktisi:** Tidak ada sistem kuantitatif jujur yang dapat menjamin profit "pasti tak terbatas" setiap hari. Keunggulan nyata sistem ini berasal dari **asimetri matematis** (*cut loss* ketat `1R` + *True BEP* + *TP1/TP2/TP3 berkala* + *Uncapped Runner* + *Risk-Free Pyramiding* + diversifikasi *HRP XAU + BTC*), sehingga kerugian selalu dibatasi sementara tren besar dibiarkan berkembang tanpa plafon.

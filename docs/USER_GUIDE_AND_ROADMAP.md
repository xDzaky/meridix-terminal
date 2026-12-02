# Panduan Lengkap Penggunaan, Fitur Sistem, Knowledge Base & Roadmap Kalibrasi

Dokumen ini menjadi panduan utama bagi trader, quant developer, dan AI coding agent untuk memahami **cara memakai sistem**, **membedah seluruh fitur & sumber knowledge**, serta **menguji dan meningkatkan akurasi sinyal** dari waktu ke waktu menuju profitabilitas yang terukur.

---

## 1. Alur Penggunaan User (User Journey)

Sistem ini mendukung **3 mode penggunaan utama** yang dapat dijalankan secara terpisah maupun bersamaan:

### A. Mode 1 — Terminal Analisis Interaktif (Dashboard Web + API)
Cocok untuk analisis manual sebelum sesi London/New York Open atau saat memantau pergerakan pasar secara langsung:

1. **Nyalakan Server:**
   ```bash
   cd /home/dzaky/Desktop/rt-market
   npm --prefix dashboard run build
   uvicorn src.api.main:app --host 0.0.0.0 --port 8000
   ```
2. **Buka `http://localhost:8000`** di browser:
   * **Cek Status Feed (Header Kanan Atas):** Pastikan badge hijau bertuliskan **`FEED: LIVE VERIFIED`** (`twelvedata_live` / `yahoo_comex_live` untuk XAU, `okx_public_swap` / `yahoo_btc_live` untuk BTC) dan **`WS CONNECTED`**. Jika muncul `SIMULATED_FALLBACK` atau `STALE_ERROR`, sistem otomatis mengunci eksekusi ke `NEUTRAL`.
   * **Pilih Aset & Timeframe:** Klik tab **`XAU/USD`** atau **`BTC/USDT`**, pilih timeframe eksekusi (`15m`, `1H`, `4H`, `1D`), masukkan modal (`Equity USD`) dan batas risiko (`0.50%–1.00%`), lalu klik **Recalculate**.
   * **Baca Keputusan 7-Faktor & Chart:**
     * Lihat arah akhir (`STRONG_BUY`, `BUY`, `NEUTRAL`, `SELL`, `STRONG_SELL`), skor komposit `[-100, +100]`, `HTF EMA Bias`, serta kontribusi tiap faktor.
     * Periksa K-Line Chart untuk melihat posisi harga relatif terhadap `Session VWAP`, `EMA 50/200`, `SuperTrend(10,3)`, zona **SMC Order Block** + label `BOS`/`CHoCH`, serta garis putus-putus **`SL`**, **`TP1`**, dan **`TP2`**.
   * **Validasi Probabilitas & Firewall:**
     * Panel **Time Machine Odds & Risk Firewall** menampilkan hasil 10.000x simulasi *block-bootstrap* (`P(TP1 First)`, `P(SL First)`, `Expected R`) dan status 7 aturan *Risk Firewall*.
   * **Analisis Kualitatif On-Demand:**
     * Apabila pasar sedang `NEUTRAL` atau terjadi konflik antara teknikal vs makro, klik **`Run Deep Analysis Now`** di panel **Multi-Agent Bull vs. Bear** untuk memicu debat terstruktur kapan saja.

---

### B. Mode 2 — AFK / Unattended Paper-Trading (`Autopilot`)
Cocok untuk menguji performa sinyal secara otonom selama 4–5 jam (atau seharian) tanpa perlu menatap layar:

```bash
cd /home/dzaky/Desktop/rt-market
python3 -m src.api.autopilot --hours 4 --timeframe 15m --poll 45
```

**Alur kerja di balik layar setiap 45 detik:**
1. **Rate-Limited & Incremental Fetch:** Hanya menarik data baru setelah batas bar + 20 detik jeda settle provider (`TWELVEDATA_LIMITER`: maks 7 req/60s, cap 780/hari; fallback otomatis ke Yahoo Finance `GC=F` & `BTC-USD`).
2. **Completed-Bar-Only Evaluation:** Candle yang masih berjalan (*unclosed*) dibuang sebelum analisis agar sinyal **100% bebas repainting**.
3. **Real Journal Firewall:** Membaca `data/paper_journal.sqlite3` untuk mengirim `daily_pnl_pct`, `trades_today`, dan `cooldown_min` nyata ke `evaluate_risk_firewall`.
4. **Simulasi Manajemen Posisi Otomatis:**
   * Membuka trade paper hanya jika `execution_allowed == True`.
   * Mengecek `SL` lebih dulu secara konservatif pada setiap bar tertutup berikutnya.
   * Jika `TP1` tercapai: menutup 40% posisi (+1.5R proporsional) dan **menggeser SL ke harga entry (breakeven)**.
   * Jika `TP2` tercapai: menutup 40% posisi lagi (+2.5R proporsional), lalu sisa 20% mengikuti **trailing stop `SuperTrend(10,3)`**.
   * **Time-Stop & Rollover:** Menutup posisi jika ditahan > `32` bar atau saat **XAU/USD rollover pukul `21:00 UTC`** sebelum spread melebar.
5. **Output & Monitoring:**
   * Heartbeat live tersimpan di `data/autopilot_status.json` (dan bisa diakses via `GET /api/v1/autopilot/status` jika `uvicorn` ikut berjalan).
   * Log event lengkap di `data/autopilot_events.jsonl`.
   * Laporan kinerja Markdown otomatis dibuat di `reports/autopilot_YYYYMMDD_HHMM.md` saat durasi selesai atau saat ditekan `Ctrl+C`.

---

### C. Mode 3 — Produksi Penuh (Docker Compose + Telegram + TimescaleDB)
Cocok untuk deployment jangka panjang di server/VPS:
```bash
cp .env.example .env
# Isi TWELVEDATA_API_KEY, FRED_API_KEY, TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID, GEMINI_API_KEY
docker compose up -d --build
```
Menjalankan 5 container terisolasi: `redis` (Streams), `timescaledb` (PostgreSQL 16 hypertables), `api` (`uvicorn`), `worker`, dan `dashboard`.

---

## 2. Peta Lengkap Fitur Sistem

| Lapisan | Fitur | File Implementasi |
| :--- | :--- | :--- |
| **Feed & Sanity** | Cascade multi-sumber (`TwelveData` → `Yahoo GC=F` untuk XAU; `ccxt` → `OKX` → `TwelveData` → `Yahoo BTC-USD` untuk BTC), sliding-window rate limiter, cooldown error, & anti-overwrite `429`. | `src/core/ratelimit.py`, `src/ingestion/xau_stream.py`, `src/ingestion/btc_backfill.py`, `src/ingestion/yahoo_feed.py` |
| **Feed Guard** | Validasi `is_mock`, *staleness* (`> 2×ΔTF`), & deviasi harga (`> 1.5%` terhadap anchor). Mengunci sinyal ke `NEUTRAL` jika feed tidak valid. | `src/core/feed_guard.py` |
| **Makro & On-Chain** | FRED/ALFRED *point-in-time* (`DFII10`, `DTWEXBGS`, `T10Y2Y`, `WALCL`, `WTREGEN`, `RRPONTSYD`), estimasi CME FedWatch Cut %, live Gold/Silver Ratio (`GC=F/SI=F`), CFTC COT 52w + proteksi *crowded* `> 0.90`, BTC ETF 5d Z-score, MVRV, Exchange Netflow, Coinbase Premium, & Perp Annualized Basis. | `src/ingestion/macro_fred.py`, `src/ingestion/cot_cftc.py`, `src/ingestion/onchain_btc.py` |
| **Berita & Kalender** | Live RSS aggregator (Kitco, FXStreet, TradingView, CoinDesk, The Block, Cointelegraph, Bitcoin Magazine), *event tagging* (`#fomc`, `#cpi`, `#etf_flow`, dll.), sentimen FinBERT/Financial-VADER dengan peluruhan $\lambda = 6$ jam, serta **Event Blackout Gate** (`[t - 30m, t + 15m]`). | `src/ingestion/news_calendar.py`, `src/quant/sentiment_finbert.py` |
| **Teknikal & SMC** | Indikator presisi TA-Lib (`EMA`, `SMA`, `RSI`, `MACD`, `ATR`, `BBANDS`, `Keltner`, `TTM Squeeze`, `SuperTrend(10,3)`, `Anchored VWAP`, `OBV`, `Volume Profile`), divergensi RSI 5-bar kausal, **SMC non-repainting** (`BOS`, `CHoCH`, `EQH/EQL`, `Weak High/Strong Low`, `Order Block`), plus **Level & Regime Toolkit** (`ADX(14)` regime damping, `Classic Pivots`, `Fibonacci`, `Donchian`, `Ichimoku Cloud` BTC). | `src/quant/indicators.py`, `src/quant/smc.py`, `src/quant/levels.py`, `src/quant/orderflow.py` |
| **Foundation ML** | Tokenisasi geometri K-line (*log-return, body ratio, upper/lower wick, relative volume*) & proyeksi autoregresif $H = 12$ bar dari jendela kausal $L = 256$ bar. | `vendor/kronos/model.py`, `src/quant/kronos_predictor.py` |
| **Confluence & Gates** | Skor komposit 7-faktor `[-100, +100]`, penyesuaian rezim ADX, dan **Hard Gates** (`BLACKOUT_MODE`, `HTF EMA Bias`, `FeedGuard`). | `src/quant/signal_scorer.py` |
| **Time Machine** | 10.000x *empirical block-bootstrap* Monte Carlo (`block=4`, `horizon=32`, seed deterministik) untuk `P(TP1)`, `P(SL)`, `P(Open)`, dan `E[R]` dua arah (Long & Short). | `src/quant/timemachine.py` |
| **Risk & Portfolio** | ATR 3-tier TP ladder (`R:R >= 1:2`), *fixed fractional sizing* (`0.5%–1.0%`), penalti korelasi lintas aset 30% ($\rho_{30} > 0.65$), **skfolio HRP** & **95% CVaR**, plus **7-Check Risk Firewall**, London/NY ORB, & Telegram alert dedupe 45m. | `src/risk/position_sizer.py`, `src/risk/portfolio_skfolio.py`, `src/risk/firewall.py`, `src/api/notifier_telegram.py` |
| **Multi-Agent** | Debat terstruktur **Bull vs. Bear** (otomatis saat $|S| \ge 35$ / *regime shift*, atau manual via tombol *Run Deep Analysis Now*), bounded `±10` poin, sandboxed tool reader. | `src/agents/graph.py`, `src/agents/prompts.py`, `src/agents/tools.py` |
| **Backtest & Audit** | Simulasi kausal bar-by-bar dengan biaya transaksi realistis (`2.5 bps` XAU / `8.0 bps` BTC), guard sampel `N < 30`, dan **Per-Factor RankIC Ablation** ($H \in \{4, 12, 24\}$). | `src/backtest/nautilus_runner.py`, `src/backtest/diagnostics.py` |

---

## 3. Keseluruhan Knowledge & Sumber Referensi

### A. Domain Knowledge Praktisi Pasar (Gold & Crypto)
1. **Top-Down Multi-Timeframe Discipline:** `1W`/`1D` mengunci bias struktural; `4H` SuperTrend + `1H`/`15m` SMC/momentum mencari presisi entry. Sesi **London–New York Overlap (`12:00–16:00 UTC`)** mendapat bobot likuiditas tertinggi pada Gold (`1.10×`), sedangkan rollover spread pukul `21:00 UTC` dihindari.
2. **Minimalist High-Signal Rule + Asset-Specific Overlays:** Menghindari *indicator bloat* dengan memadukan Trend + Momentum + Volume/Volatility + overlay spesifik aset:
   * **Gold:** `DFII10` (10Y Real Yield, korelasi negatif kuat), `DTWEXBGS` (USD), `T10Y2Y` (Yield Curve), Gold/Silver Ratio, CFTC Managed Money COT 52w, Anchored VWAP, Volume Profile, Donchian, Pivots, Fibonacci.
   * **Bitcoin:** US Net Liquidity (`WALCL - WTREGEN - RRPONTSYD`), Spot ETF Net Flows, MVRV Z-Score, Exchange Netflow, Taker CVD, Open Interest regime, Funding Rate Z-Score, Coinbase Premium, Perp Annualized Basis, dan Ichimoku Cloud.
3. **Zero Look-Ahead & Research-to-Live Parity:** Strategi backtest menggunakan kelas skor dan risk sizer yang persis sama dengan engine live, memakai vintage date ALFRED dan pivot kausal ($p + L \le t$).

### B. Repositori Open-Source & Referensi Kuantitatif yang Diadopsi

| Referensi / Repositori | Kontribusi pada `rt-market` |
| :--- | :--- |
| **[nautechsystems/nautilus_trader](https://github.com/nautechsystems/nautilus_trader)** | Pola *event-driven* & paritas penuh antara backtest dan live engine (`src/backtest/nautilus_runner.py`). |
| **[shiyu-coder/Kronos](https://github.com/shiyu-coder/Kronos)** ([Paper](https://arxiv.org/pdf/2508.02739)) | Konsep tokenisasi K-line & proyeksi horizon $H=12$ dari context window $L=256$ (`vendor/kronos/model.py`). |
| **[skfolio/skfolio](https://github.com/skfolio/skfolio)** | Hierarchical Risk Parity (HRP) & 95% CVaR lintas aset (`src/risk/portfolio_skfolio.py`). |
| **[microsoft/qlib](https://github.com/microsoft/qlib)** | Metodologi evaluasi faktor **RankIC / ICIR** & audit ablasi faktor (`src/backtest/diagnostics.py`). |
| **[stefan-jansen/machine-learning-for-trading](https://github.com/stefan-jansen/machine-learning-for-trading)** | Fitur stasioner bebas *data leakage* dan *purged evaluation* (`tests/test_no_lookahead.py`). |
| **[jakeschincariol/day-trader-skill](https://github.com/jakeschincariol/day-trader-skill)** | Pola **Time Machine 10.000x block-bootstrap** (`src/quant/timemachine.py`), **Completed-Bar Entry State Machine**, **London/NY ORB**, dan **Hard Risk Firewall** (`src/risk/firewall.py`). |
| **[tauricresearch/tradingagents](https://github.com/tauricresearch/tradingagents)** | Pola multi-agen spesialis (Macro, Flow, Quant) + debat *Bull vs. Bear* (`src/agents/graph.py`). |
| **[ProsusAI/finBERT](https://huggingface.co/ProsusAI/finbert)** | Skor sentimen finansial 3-kelas dengan peluruhan waktu $\lambda = 6$ jam (`src/quant/sentiment_finbert.py`). |
| **[ta-lib/ta-lib-python](https://github.com/ta-lib/ta-lib-python)** | Presisi indikator standar industri (`< 1e-9`) dan pola streaming `O(1)` (`src/quant/indicators.py`). |
| **[freqtrade/freqtrade](https://github.com/freqtrade/freqtrade)** | Pola notifikasi Telegram, trailing stop, dan pemisahan indikator/entry/exit (`src/api/notifier_telegram.py`). |
| **[goldmansachs/gs-quant](https://github.com/goldmansachs/gs-quant)** | Metrik volatilitas terealisasi & korelasi bergulir 30-hari XAU–BTC (`src/risk/portfolio_skfolio.py`). |
| **[hummingbot/hummingbot](https://github.com/hummingbot/hummingbot)** | Konsep mikrostruktur *taker buy/sell* & order flow (`src/quant/orderflow.py`, `src/ingestion/btc_stream.py`). |
| **[HKUDS/Vibe-Trading](https://github.com/HKUDS/Vibe-Trading)** | Pola agen interaktif + mitigasi celah *path traversal* `CVE-2026-114106` (`src/agents/tools.py`). |
| **[cantaro86/Financial-Models-Numerical-Methods](https://github.com/cantaro86/Financial-Models-Numerical-Methods)** | Pemisahan rezim *trending* vs *mean-reverting* (`src/quant/levels.py`). |
| **[bmoscon/cryptofeed](https://github.com/bmoscon/cryptofeed)** & **[ccxt/ccxt](https://github.com/ccxt/ccxt)** | Konektor stream WebSocket & backfill bursa kripto (`src/ingestion/btc_stream.py`, `btc_backfill.py`). |
| **[twelvedata/twelvedata-python](https://github.com/twelvedata/twelvedata-python)**, **[mortada/fredapi](https://github.com/mortada/fredapi)**, **[Mcamin/cftc-cot](https://github.com/Mcamin/cftc-cot)** | Konektor spot XAU/USD, ALFRED/FRED makro, dan arsip ZIP CFTC COT (`src/ingestion/`). |
| **LuxAlgo Smart Money Concepts** | Metodologi struktur harga non-repainting `BOS`, `CHoCH`, `EQH/EQL`, `Weak High / Strong Low`, dan `Order Block` (`src/quant/smc.py`). |
| **[wilsonfreitas/awesome-quant](https://github.com/wilsonfreitas/awesome-quant)** | Direktori referensi pustaka quant untuk ekspansi instrumen masa depan. |

---

## 4. Panduan Testing, Kalibrasi & Pembaruan ke Depan (Menuju Profit Konsisten)

Agar sistem ini berkembang dari sekadar *signal engine* menjadi mesin *alpha* yang presisi dan konsisten profit, ikuti siklus iterasi 4 langkah berikut:

### Langkah 1 — Audit Faktor dengan `RankIC Ablation`
Setiap kali Anda mengubah logika indikator atau menambah sumber data baru, periksa field `factor_ablation` dari endpoint `GET /api/v1/backtest/summary?timeframe=1H`:
* **Target sehat:** `rank_ic_12 > +0.02` dan `status == "CONSTRUCTIVE"`.
* **Jika muncul `INVERSION_WARNING` (`rank_ic_12 < -0.02`):** Faktor tersebut pada aset/timeframe tersebut justru bersifat *mean-reverting* atau memiliki bias parameter. Kurangi bobotnya di `config/weights.yaml` atau ubah perannya menjadi filter kontraris.
* **Aturan Sampel Minimum:** Jangan pernah mengambil kesimpulan dari `total_trades < 30`. Kumpulkan minimal **1–2 tahun data historis riil** (`~8.700` bar `1H`) sebelum mengunci bobot baru.

### Langkah 2 — Tuning Parameter Terkontrol (`config/weights.yaml` & `config/assets.yaml`)
* **Jangan ubah kode Python untuk eksperimen bobot** — ubah angka di `config/weights.yaml` (bobot 7 faktor, threshold `35`/`60`, penalti ADX/korelasi) dan `config/assets.yaml` (ATR multiplier SL `1.5` vs `2.0`, target TP1/TP2).
* Jalankan suite pengujian setelah setiap perubahan untuk memastikan tidak ada regresi logika maupun *look-ahead bias*:
  ```bash
  ruff check src vendor tests
  pytest tests -q
  npm --prefix dashboard run typecheck && npm --prefix dashboard run lint && npm --prefix dashboard test
  ```

### Langkah 3 — Kalibrasi 14-Day Paper Forward Testing (`Autopilot`)
Sebelum menghubungkan eksekusi uang riil:
1. Jalankan `python3 -m src.api.autopilot --hours 24 --timeframe 15m --poll 45` (atau via `systemd` / `tmux` di VPS) selama **14 hari penuh** agar terkumpul `N >= 30` closed paper trades di `data/paper_journal.sqlite3`.
2. Bandingkan metrik prediksi **Time Machine** (`tm_expected_r`) terhadap **realisasi aktual** (`realized_r`) di tabel `paper_trades`:
   * Jika rata-rata `realized_r > +0.15 R`, `Profit Factor > 1.3`, dan *Max Drawdown* terkendali, maka sistem sudah terkalibrasi secara empiris.
   * Periksa bagian **"Why trades were blocked (firewall tally)"** di laporan `reports/autopilot_*.md` untuk melihat apakah ada aturan firewall yang terlalu ketat atau justru menyelamatkan akun dari hari-hari buruk.

### Langkah 4 — Upgrade Sumber Data Menuju Level Institusional (Opsional Bertahap)
Saat ingin menaikkan akurasi ke level lebih tinggi:
1. **Price Feed Ultra-Low-Latency:** Perbarui `TWELVEDATA_API_KEY` (atau hubungkan **MetaTrader 5 / OANDA v20** untuk XAU/USD) dan jalankan worker di VPS luar negeri agar `cryptofeed` (`TRADES` + `L2_BOOK` + `LIQUIDATIONS` Binance/Bybit) terhubung langsung tanpa blokir SSL ISP.
2. **Real-Time Economic Calendar API:** Sambungkan feed kalender ekonomi JSON terstruktur (mis. ForexFactory/TradingEconomics/OpenBB) ke `NewsAndCalendarMonitor` agar jadwal event dadakan (*unscheduled Fed speeches* / rilis CPI aktual) ter-update otomatis.
3. **NLP & AI Aktif Penuh:** Isi `GEMINI_API_KEY` di `.env` agar debat *Bull vs. Bear* memakai LLM Gemini, aktifkan `use_finbert_weights=True` di `engine_service.py` bila berjalan di server dengan GPU/RAM cukup untuk bobot `ProsusAI/finbert`, dan isi `CRYPTOQUANT_API_KEY` untuk data on-chain BTC riil.

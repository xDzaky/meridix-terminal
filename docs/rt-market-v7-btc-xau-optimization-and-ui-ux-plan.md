# Audit Forensik Screenshot & Upgrade Blueprint v7: BTCAlphaV2 Restoration, XAU/USD Profit Expansion & Institutional UI/UX Overhaul (`rt-market`)

**Document Version:** 7.0\
**Target Repository:** `https://github.com/xDzaky/rt-market` (Referensi commit: `05ebf4eb4ddf67cebaf7b4380041ac9891c95b06`)\
**Target Coding Agent:** **Gemini 4 Carbon**\
**Audit Basis:** Inspeksi visual langsung terhadap *full-page screenshot* aplikasi `rt-market` yang berjalan (`image_b269c8.png`), termasuk data *live terminal* BTC/USDT dan hasil *Multi-Year Backtest Lab* XAU/USD (`2021-12-01` → `2026-12-01`, `279 trades`, `+38.13%`, `OOS RankIC +0.1023`). *(Catatan: Akses pembacaan langsung ke halaman diff GitHub commit `05ebf4eb` masih dibatasi di sesi ini, sehingga seluruh temuan didasarkan pada bukti langsung dari UI runtime di screenshot.)*

---

## 1. Audit Forensik Langsung dari Screenshot (`image_b269c8.png`)

Hasil *Multi-Year Backtest* XAU/USD (`Rp10.000.000 → Rp13.812.640`, `PF 1.31`, `Sharpe 1.03`, `Sortino 1.95`, `OOS RankIC +0.1023`, `279 trades`) membuktikan bahwa **pipeline data historis riil & Walk-Forward engine kamu sudah mulai bekerja dengan sehat!** Namun, inspeksi detail pada *screenshot* mengungkap **7 bug kritis (data, strategi, dan UI/UX)** yang langsung menjelaskan mengapa profit XAU masih tertahan dan mengapa sinyal BTC sedang terganggu:

| ID | Area | Temuan Langsung pada Screenshot | Akar Masalah & Dampak |
| :---: | :--- | :--- | :--- |
| **BUG-01** | **BTC Live Chart Data Cliff (P0)** | Chart BTC/USDT datar di `~$88,000` lalu **jatuh vertikal satu candle ke `$59,701.44`** (`FEED: LIVE VERIFIED (yahoo_btc_live)`). | *Data splice bug* (menggabungkan 2 sumber harga berbeda / bar outlier korup), merusak `HTF EMA (-1.00)`, `SMC OB [88626-89160]`, dan membuat `Time Machine Expected R = -0.161R`. |
| **BUG-02** | **XAU Early-BEP Profit Choking (P0)** | Pada XAU/USD 4H: `Win Rate 59.1%`, tetapi **`BEP Rate 58.1%`** (`43` dari `81` trade di 2025 berakhir BEP `+0.18R`), sehingga `E[R]` hanya `+0.125R`. | Pemicu BEP terlalu cepat! Hampir semua trade yang arahnya benar langsung tersapu di `+0.18R` saat *pullback* normal sebelum sempat mencapai `+2.5R`–`+4.0R`. |
| **BUG-03** | **XAU 2025 Secular Bull Underperformance (P1)** | Tahun `2025` mencatat `-1.75%` (`PF 0.92`, `Max DD 9.08%`) sementara grafik harga emas di *Historical Replay* justru melesat naik tajam; *Trade Ledger* penuh posisi `SHORT`. | Sistem terlalu sering mengambil **counter-trend SHORT** saat emas berada dalam *secular bull trend* kuat (`1D Close > EMA50 > EMA200`). |
| **BUG-04** | **Yearly Breakdown Math Bug (P1)** | Tahun `2022`: `Net PnL = Rp95.251` (hijau) dan `PF = 1.90`, tetapi kolom `Return` tertulis **`-0.70%` (merah)**. | Kesalahan pembagi (*denominator*) atau *initial equity offset* saat menghitung persentase return tahun pertama. |
| **BUG-05** | **Duplicate & Conflicting Backtest Panels (P1)** | Panel `Deterministic Backtest Tearsheet` menampilkan `XAU N<30 (1), RankIC -0.202` sementara `Multi-Year Backtest Lab` di bawahnya menampilkan `279 trades, RankIC +0.1023`. | Dua komponen backtest terpisah dengan sumber data berbeda membuat dashboard membingungkan. |
| **BUG-06** | **Empty Loss Autopsy & Unfiltered News (P1)** | Panel `Loss Autopsy & Failure Insights` **kosong melompong**; panel FinBERT memuat berita tidak relevan (*"Amazon enters open-weight AI race"*, *"Warren Buffett dies at 96"*) plus 3 item `Offline Fallback (0.00)`. | Komponen UI *Loss Autopsy* belum terhubung ke payload API, dan scraper RSS belum memakai *entity/keyword filter* khusus XAU/BTC. |
| **BUG-07** | **UI/UX Clutter & State Desync (P2)** | Dropdown header menunjukkan `1H` tetapi kartu sinyal tertulis `Exec Timeframe: 15m`; input form berwarna putih mencolok di tema gelap; label `SL`/`ENTRY` di *Historical Replay* saling bertumpuk; halaman terlalu panjang (\~2800px) tanpa tab. | Mengganggu keterbacaan cepat saat pemantauan *real-time*. |

---

## 2. BTC/USDT Optimization: Mengapa `BTCAlphaV2` Lebih Baik dari Recovery & Upgrade Lanjutan

Temuanmu bahwa **`BTCAlphaV2` murni lebih profitable dibanding `BTC/USDT (Dengan Recovery)`** sepenuhnya akurat secara kuantitatif:

* **Alasan Matematis:** BTC adalah aset *momentum/liquidation-cascade*. Ketika BTC menembus Stop-Loss, itu sering kali merupakan awal dari **gelombang likuidasi searah**, bukan *stop-hunt* tipis seperti di Forex. Melakukan `SECOND_CHANCE_SWEEP` re-entry justru menabrak momentum (*catching a falling knife*) dan menambah kerugian kedua (`-0.75R`).

### Spesifikasi Perbaikan BTC (`src/strategies/btc_alpha_v2_plus.py`)

1. **Kunci `BTCAlphaV2` sebagai Champion & Matikan `SL_RECOVERY` Default untuk BTC:**
   * Set `btc_enable_sweep_recovery = False`. (Jika ingin menguji *flip*, hanya izinkan `STRUCTURAL_FLIP` saat $\text{RVOL} \ge 2.2$ **AND** `Spot CVD` berbalik searah).
2. **Perbaikan P0 Data Feed BTC (Hapus Cliff `$88k → $59.7k`):**
   * Ganti `yahoo_btc_live` dengan **Single-Source Binance Spot/Perp (`ccxt` REST backfill 300 bar + WebSocket live)** agar tidak pernah ada pencampuran sumber harga.
   * Tambahkan **Single-Bar Outlier Guard:** Jika $|C_t / C_{t-1} - 1| > 0.15$ pada bar `1H` (tanpa konfirmasi lintas bursa), tolak bar tersebut dan picu *clean resync* otomatis.
3. **3 Indikator Penguat untuk `BTCAlphaV2+` (Meningkatkan Sharpe & Menurunkan DD):**
   * **Kaufman Efficiency Ratio (`KER_20`):** Blokir sinyal *breakout* jika $\text{KER}_{20} < 0.22$ (*sideways chop*).
   * **Spot–Perp CVD + Funding Squeeze Filter:** Beri *multiplier* `1.20×` saat `Spot CVD > 0` & `Funding Z-Score < -0.8`; blokir Long baru saat `Funding Z-Score > +2.0` & `OI` melonjak.
   * **Adaptive Chandelier Runner (`30% TP1 @ +1.5R + BEP` | `35% TP2 @ +3.0R` | `35% Runner @ Chandelier 3.0 × ATR`):** Mengoptimalkan *fat-tail trend* khas BTC tanpa memotong pemenang terlalu cepat.

---

## 3. XAU/USD Profit Expansion: Mendongkrak Profit Melampaui `+38%` (2021–2026)

Dengan `OOS RankIC +0.1023` dan `Win Rate 59.1%`, sinyal dasar XAU/USD kamu **sebenarnya sudah punya edge yang sangat bagus**—masalah utamanya adalah **manajemen exit yang mencekik profit (`BEP Rate 58.1%`)** dan **counter-trend SHORT di tahun *bull* 2025**.

### 3.1 Fix #1 — Delayed BEP & Asymmetric Profit Letting (Memecahkan `BEP Rate 58.1%`)

* **Masalah Saat Ini:** Menggeser SL ke BEP terlalu awal membuat 162 dari 279 trade hanya menghasilkan `+0.18R` alih-alih `+2.0R`–`+4.0R`.
* **Aturan Exit Baru (`XAU_EXIT_V7`):**
  1. **Jangan geser ke BEP di `+1.0R`!** Tunda pemicu BEP hingga harga mencapai **`+1.5R`** **ATAU** terbentuk **`4H` / `1H` Break of Structure (`BOS`)** searah.
  2. **Perkecil Partial `TP1`:** Tutup hanya **`20%`** posisi di `+1.5R` (cukup untuk menutup biaya & psikologi), simpan **`40%`** untuk `TP2` (`+3.0R`), dan biarkan **`40%`** berjalan dengan *Trailing Stop* `SuperTrend(10, 3)` / `2.5 × ATR`.
  3. **Target Metrik:** Menurunkan `BEP Rate` dari `58.1%` menjadi **`20%–30%`** dan menaikkan `Expectancy E[R]` dari `+0.125R` ke **`+0.25R s.d. +0.38R`** (secara matematis melipatgandakan *compounding* 5 tahun dari `+38%` menuju potensi **`+90% s.d. +160%`** pada risiko `1%` yang sama!).

### 3.2 Fix #2 — Secular Trend Guard & Pyramiding Add-On (Mengatasi Tahun 2025 `-1.75%`)

1. **Secular Bull Trend Filter (`1D`):**
   * Jika `1D Close > EMA 50 > EMA 200` **AND** kemiringan `EMA 50 (20 bar) > 0`:
     * **LONG Bias Penuh (`1.0×`–`1.25×` risk):** Aktifkan semua setup Long (`Pullback VWAP/EMA20`, `Squeeze Breakout`, `Sweep Bullish`).
     * **Counter-Trend SHORT Guard:** **Blokir seluruh SHORT** kecuali terjadi konfluensi ekstrem: `Daily Bearish CHoCH` **AND** `10Y Real Yield (DFII10)` naik **AND** `DXY` menembus `EMA 20` naik!
2. **Risk-Free Trend Pyramiding (Scaling-In pada Tren Besar Emas):**
   * Ketika posisi Long pertama sudah berstatus **`BEP_ARMED` (risiko = `0%`)**, dan harga mencetak *pullback* sehat ke `4H EMA 20 / Order Block` diikuti *Bullish Engulfing / Pin Bar* searah tren utama:
     * Izinkan **1× Add-On Position** sebesar **`0.5×` base risk** dengan SL sendiri di bawah *swing low* baru. Total risiko aktif portofolio tetap $\le 0.5\%$ karena posisi pertama sudah bebas risiko, tetapi potensi profit pada reli besar emas melonjak drastis!

### 3.3 Fix #3 — Penguatan Fundamental, Volume & News Filtering

* **Strict News Entity Filter (`src/ingestion/news_calendar.py`):**
  * Berita hanya boleh masuk ke pipeline FinBERT jika judul/ringkasannya cocok dengan regex domain:
    * **XAU Filter:** `\b(gold|xau|bullion|comex|fed|fomc|powell|cpi|pce|nfp|real yield|treasury|dxy|dollar|central bank|geopolitic)\b`
    * **BTC Filter:** `\b(bitcoin|btc|crypto|etf|sec|binance|coinbase|halving|on-chain|funding rate|liquidation|microstrategy|tether|stablecoin)\b`
  * Berita teknologi/saham umum (Amazon, Warren Buffett, dll.) **wajib dibuang sebelum masuk FinBERT**, dan item `Offline Fallback` tidak boleh ikut menyumbang bobot ke `S_news`.
* **Gold Intermarket & Volume Confirmation:**
  * Tambahkan **Gold/Silver Ratio (`XAU/XAG`) Slope** (penurunan `XAU/XAG` saat XAU naik = konfirmasi *broad precious-metal momentum* yang sangat kuat) dan **Relative Volume (`RVOL >= 1.25`)** pada setiap *breakout* `4H`/`1H`.

---

## 4. Institutional UI/UX Redesign Specification (`rt-market` Dashboard v7)

Tampilan saat ini terlalu panjang dalam satu halaman vertikal (\~2800px) dan memiliki beberapa kontras komponen yang bertabrakan. Berikut spesifikasi desain ulang UI/UX agar setara terminal *quant* profesional (seperti Bloomberg/TradingView Dark):

### 4.1 Arsitektur Navigasi 4-Tab (Menghilangkan Scroll Wall)

Pindahkan navigasi ke **Sticky Top Bar** yang menampilkan *Live Asset Switcher* (`XAU/USD` & `BTC/USDT` lengkap dengan harga live, `% 24h`, dan *Feed Health Pill*) diikuti 4 Tab utama:

1. **Tab 1 — `Live Terminal` (Pemantauan Real-Time 24/7):**
   * **Layout 12-Kolom (Viewport-Fit):**
     * Kiri (8 kolom): **K-Line Chart Interaktif** dengan *toggle* layer (`VWAP`, `EMA 50/200`, `SuperTrend`, `SMC OB/BOS/CHoCH`, `SL/TP/BEP Lines`) + *Timeframe Switcher* tunggal yang **sinkron 100%** dengan kartu sinyal (memperbaiki bug `1H` vs `15m`).
     * Kanan (4 kolom): **Composite Signal Gauge**, **Factor Breakdown Compact Bars**, **ATR + Leverage Ticket** (menampilkan `Lots`, `Required Margin`, `Effective Leverage`, `Est. Liquidation`), dan **Time Machine Odds + Risk Firewall Badge**.
   * Bawah (12 kolom, ringkas): **Multi-Agent Bull vs. Bear Synthesis** (dengan tombol *Run Deep Analysis Now*).
2. **Tab 2 — `Backtest & Capital Lab` (Terpadu — Hapus Panel Tearsheet Duplikat!):**
   * **Hapus** panel `Deterministic Backtest Tearsheet` yang terpisah (`N<30`) dan satukan seluruh metrik di satu lab ini.
   * **Compact Filter Bar (Dark-Themed Controls):** Semua input (`Initial Balance`, `FX Rate`, `Date Picker`, `Leverage`, `Account Type: Standard / Cent-Micro`, `Strategy Mode: BTCAlphaV2 / XAU_V7`, toggle `Delayed BEP`, `Pyramiding`, `SL Recovery`) memakai gaya gelap seragam (`bg-[#0F172A] border-[#334155] text-slate-100 rounded-lg`) — **hilangkan seluruh kotak input putih native HTML!**
   * **KPI Strip (6 Kartu Utama):** `Final Equity (IDR/USD)`, `Net Return & CAGR`, `Win Rate vs BEP Rate`, `Profit Factor & E[R]`, `Sharpe / Sortino`, `Max DD & OOS RankIC`.
   * **Dual Visuals:** Kiri = **Equity Curve + Underwater Drawdown Chart**; Kanan = **Historical Replay Chart** dengan label harga `ENTRY / SL / BEP / TP` diletakkan rapi sebagai **right-axis pill badges** (anti-tumpuk!).
   * **Bottom Split:** Kiri = **Yearly Performance Breakdown** (dengan perbaikan rumus *return* tahun pertama); Kanan = **Filterable Trade Ledger** (filter by `WIN / BEP / SL / LONG / SHORT`, klik baris untuk *auto-zoom* ke candle trade di Replay Chart).
3. **Tab 3 — `Loss Autopsy & Meta-ML` (Mengisi Panel yang Sebelumnya Kosong!):**
   * **4-Bucket SL Distribution Chart:** `Wick Stop-Hunt %`, `Profit Giveback %`, `Adverse Regime %`, `Spread/Shock %`.
   * **MAE vs. MFE Interactive Scatter Plot:** Menampilkan titik hijau (Menang) vs merah (SL) untuk melihat visual apakah SL terlalu sempit atau BEP terlalu cepat.
   * **Meta-Labeler Health Card:** OOS AUC, Brier Score, jumlah trade yang di-VETO, dan perbandingan *Before vs. After Meta-Labeling*.
4. **Tab 4 — `Macro, News & 24/7 Ops`:**
   * Grid **Macro FRED, CFTC COT, On-Chain & Intermarket (`DXY`, `DFII10`, `XAU/XAG`)**.
   * **Filtered Live News Stream** (hanya berita XAU/BTC yang lolos regex filter, dengan *clickable source link* dan badge *FinBERT sentiment*).
   * **48h High-Impact Blackout Calendar** + **24/7 Daemon Status Panel** (Heartbeat, Active Positions, Circuit Breakers `-2% / -5% / -10%`, dan tombol `Pause / Resume / Flatten`).

### 4.2 Visual & Typography Standards

* **Color Tokens:** Background `#0B1120`, Surface Card `#111827`, Border `#1F2937` (1px subtle), Bullish `#10B981`, Bearish `#EF4444`, Warning/BEP `#F59E0B`, Accent `#38BDF8`.
* **Tabular Numerals:** Terapkan `font-variant-numeric: tabular-nums` pada seluruh angka harga, PnL, persentase, dan tabel agar kolom selalu lurus vertikal.
* **Data Integrity Banner:** Jika `feed_status != LIVE_VERIFIED` atau terjadi *outlier jump*, tampilkan *top alert banner* berwarna amber/merah yang jelas (tidak pernah menampilkan badge hijau palsu).

---

## 5. Phased Implementation Roadmap (Untuk Gemini 4 Carbon)

### Sprint 1 — P0 Bug Fixes (BTC Data Cliff, Yearly Math, News Filter & Timeframe Sync) (Hari 1–2)

1. Ganti feed BTC dari `yahoo_btc_live` ke **Single-Source Binance REST+WS** + tambahkan *Single-Bar Jump Outlier Guard (`> 15%`)* sehingga cliff `$88k → $59.7k` hilang permanen.
2. Perbaiki bug perhitungan `Return %` pada `Yearly Performance Breakdown` (kasus `2022: +Rp95.251` vs `-0.70%`).
3. Terapkan regex *domain filter* XAU & BTC pada RSS scraper berita agar berita umum (Amazon/Buffett) & item `Offline Fallback` tidak masuk ke FinBERT.
4. Sinkronkan state `Timeframe` di header dropdown dengan `Exec Timeframe` di kartu sinyal.

### Sprint 2 — Strategy Upgrades (`XAU_EXIT_V7` + Pyramiding & `BTCAlphaV2+` Champion) (Hari 3–5)

1. Kembalikan **`BTCAlphaV2`** sebagai default Champion untuk BTC (`btc_enable_sweep_recovery = False`), tambahkan `KER_20` chop filter dan *Chandelier Exit 3.0 × ATR* untuk 35% *runner*.
2. Upgrade XAU/USD dengan **Delayed BEP (`+1.5R` / `BOS`)**, **TP1 `20%` / TP2 `40%` / Runner `40%`**, **Secular Bull Counter-Trend SHORT Guard**, dan **Risk-Free Pyramiding (`+0.5×`)**.
3. **Acceptance Criteria:** Backtest OOS XAU/USD (2021–2026, modal Rp10 juta) menunjukkan `BEP Rate` turun dari `58.1%` ke `< 32%`, tahun `2025` berbalik positif, `E[R] >= +0.22R`, dan *Net Return* meningkat signifikan di atas `+38%` dengan `Max DD <= 12%`.

### Sprint 3 — Complete UI/UX 4-Tab Redesign & Populate Loss Autopsy (Hari 6–9)

1. Refactor layout dashboard menjadi **4 Tab utama** (`Live Terminal`, `Backtest & Capital Lab`, `Loss Autopsy & Meta-ML`, `Macro, News & 24/7 Ops`) dan **hapus** panel `Deterministic Backtest Tearsheet` yang duplikat.
2. Styling ulang seluruh input form (dark theme seragam), pindahkan label `ENTRY/SL/TP` pada *Historical Replay* ke *right-axis pill badges* agar tidak bertumpuk, dan hubungkan payload `LossAutopsyRecord` agar panel **Loss Autopsy (4-Bucket Chart + MAE/MFE Scatter)** terisi penuh.
3. **Acceptance Criteria:** Zero visual overlap, zero white native inputs, 100% sinkronisasi state antar-panel, dan seluruh 4 tab responsif di layar desktop `1280px–1920px`.
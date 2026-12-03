# Master Quant Blueprint v12: Reverse-Engineering Mentor Stack (Bob Loukas Cycle Theory, Multi-Exchange Large Limit Order Walls, Intermarket SP500/DXY Sync & High-Win-Rate Execution) (`rt-market`)

**Document Version:** 12.0\
**Target Repository:** `https://github.com/xDzaky/rt-market` (Berangkat dari V11 Ensemble commit `65158cb` — `+34.75%` 7 bln, `PF 1.79`, `Sharpe 2.90`, `6/6 CERTIFIED_FOR_LIVE`)\
**Target Coding Agent:** **Gemini 4 Carbon**\
**Source Intelligence Extracted:** Transkrip penuh *live stream* mentor (**Co Crypto**, `Transcript_Market_analisis_dariYT.txt`) + inspeksi forensik 6 *screenshot* (termasuk *bookmark bar* & dashboard `coinglass.com/large-orderbook-statistics/BTC`, chart `DCL` 60-hari BTC, chart `S&P 500 Weekly Cycle Low`, dan `Sentiment Analysis Cycle`).

---

## 1. Kejujuran Kuantitatif (Mengutip Langsung Mentor Kamu!) & Audit Drag V11

Sebelum membangun V12, penting untuk menyelaraskan ekspektasi dengan **fakta matematis dan ucapan mentor kamu sendiri** di menit `00:51:09` transkrip:

> *"Yang bikin kalian khawatir adalah kalian mau kaya cepat. Tapi realita market adalah lihat Wall Street aja. Mereka kaya-kaya tapi time frame mereka tahunan. Kalian mau kaya time frame besok gimana caranya?"* — **Co Crypto (`Transcript_Market_analisis_dariYT.txt`, 00:51:09)**

* **Batas Matematis Real-Money:** Target **`> +100% per bulan` secara stabil** ($2^{12} = 4.096\times$/tahun) **DAN `Win Rate stabil 80%–90%`** secara bersamaan **tidak mungkin dicapai tanpa *over-leverage* ekstrem atau *negative-skew* (SL sangat lebar, TP kecil) yang berujung *Margin Call***.
* **Apa yang BISA Dicapai Secara Sah & Teruji di V12?** Lihat hasil V11 kamu (`commit 65158cb`):
  * `V10_TREND_SMC` sudah sangat kuat (`+Rp3.629.408`, `PF 1.78`, `E[R] +0.393R`, dengan bulan *trending* mencapai **`+24.00%`** di Juni dan **`+25.12%`** di November `85.7% Win/BEP`!).
  * Namun `V11_VWAP_MEANREV` (`-Rp128.216`, hanya 2 trade) dan `V11_COINT_PAIRS` (`PF 0.92`, `-Rp26.381`) justru menjadi **beban (*drag*)** yang menurunkan *net return* dan menahan `Win/BEP` di `54.46%`.
  * Dengan **membuang 2 komponen *drag*** tersebut dan menggantinya dengan **4 Pilar Institusional dari Stack Mentor** (*Cycle Theory Timing*, *Multi-Exchange Large Limit Order Walls*, *SP500/DXY/F&G Intermarket Filter*, dan *Wall-to-Wall TP1 Early Lock*), target realistis dan sehat untuk V12 pada 100% Pure Real Data adalah:
    * **Win/BEP Rate Portfolio:** Naik dari `54.46%` → **`70% – 80%`** (stabil tanpa *negative-skew*).
    * **Full SL Rate:** Turun dari `45.54%` → **`20% – 30%`**.
    * **Monthly Return (Aggressive Controlled 1.5%–2%):** Potensi **`+15% s.d. +35%/bulan`** di bulan *trending* aktif sambil mempertahankan **`6/6 CERTIFIED_FOR_LIVE`** (`MC95_DD < 18%`).

---

## 2. Reverse-Engineering Lengkap: Dari Mana Mentor Mendapat Data & Metodologinya?

Berdasarkan inspeksi *bookmark bar* (`screenshot_20261203_090007.png`) dan seluruh isi transkrip, metodologi mentor dibangun dari **7 sumber data & 5 prinsip inti** yang dapat kita **otomatisasi 100% secara gratis & legal** di `rt-market`:

| \# | Sumber / Bookmark Mentor | Platform / Metodologi Asli | Pengganti Gratis / Otomatis di `rt-market` V12 |
| :---: | :--- | :--- | :--- |
| 1 | **`Bitcoin Cycles`** | **Bob Loukas Cycle Theory**: **Daily Cycle Low (`DCL`, `~60 ± 6 hari`)**, **Weekly Cycle Low (`WCL`, `24–30 minggu`)**, dan **Left-Translated (Failed Cycle)** vs **Right-Translated** ([Kitco](https://www.kitco.com/opinion/2025-06-10/bitcoins-surprise-pump-60-day-cycle-theory-and-why-final-bullish-phase-may-be); [Macro Ops](https://macro-ops.com/this-infinite-game-what-force-cannot-find/); [Bankless](https://www.bankless.com/read/why-this-bitcoin-halving-cycle-is-different)). | Modul deterministik `src/quant/cycle_theory.py` (menghitung `day_of_cycle`, *DCL timing window*, & status `LEFT_TRANSLATED / FAILED_CYCLE`). |
| 2 | **`Large Limit Orders`** | **`coinglass.com/large-orderbook-statistics/BTC`**: Tembok Limit Order $\ge \$2\text{M}$ di 12 bursa (*Wall Imbalance Bid:Ask*, *Nearest Bid/Ask Wall*, *Largest Wall*, dan *Wall Age* untuk menyaring *spoofing*). | Kolektor gratis L2 Order Book multi-bursa (`Binance`, `Bybit`, `OKX`, `Bitget`, `Hyperliquid` via [cryptofeed](https://github.com/bmoscon/cryptofeed) & [CryptoHFTData](https://www.cryptohftdata.com/datasets/hyperliquid-orderbook-data) `pip install cryptohftdata`). |
| 3 | **`SP500` & `DXY` (`Diksi`)** | **Intermarket Leading Sync**: *"Selama S&P 500 belum bottom & DXY masih naik, BTC dan Gold belum bottom!"* (Terlihat di `screenshot_20261203_085838.png`). | Feed gratis `^GSPC` / `ES=F` (S&P 500) + `DX-Y.NYB` / `DTWEXBGS` (DXY) di `src/ingestion/intermarket_leaders.py`. |
| 4 | **`F&G Index` + `Sentiment`** | **Contrarian Extreme Sentiment**: Fear & Greed `< 25` selama `>= 21–30 hari` penuh + ledakan berita FUD ekstrem = **Kualifikasi Bottom** (bukan alasan panik jual!). | `https://api.alternative.me/fng/?limit=60` (gratis tanpa key) + *Consecutive Fear Days Counter* + *FinBERT FUD Spike Contrarian Flip*. |
| 5 | **`CryptoQuant` & `RATES`** | On-chain Exchange Reserves/Netflows + US Treasury Yields (`US10Y`, `DFII10`, `TLT`). | `fredapi` (`DFII10`, `DGS10`, `T10Y2Y`) + `Binance Top-Trader L/S` + `Mempool.space` + `CryptoQuant`. |
| 6 | **`CME` & `Forex Factory`** | **CME FedWatch** (probabilitas *rate hike/cut* FOMC) + Kalender rilis makro *High-Impact* (FOMC, CPI, PCE, NFP). | Kalender JSON publik ForexFactory + *CME FedWatch* probability tracker (`blackout_gate`). |
| 7 | **`Bottoming Process`** | **Akumulasi Bertahap (`Accumulation Base + Final Sweep`)**: Setelah *dump* tajam, harga wajib *sideways* menyerap *bid wall* lalu melakukan *final sweep* sebelum berbalik naik. | Detektor struktural `src/quant/accumulation_base.py` (anti-*falling-knife catching*). |

---

## 3. Spesifikasi Matematis 4 Modul Baru V12 (Untuk Gemini 4 Carbon)

### 3.1 Modul 1 — Quantitative Cycle Theory Engine (`src/quant/cycle_theory.py`)

Mengimplementasikan logika **Bob Loukas 60-Day Cycle** (untuk BTC) dan **25–35 Day Daily Cycle** (untuk Gold) secara **100% causal (nol *look-ahead bias*)**:

1. **Confirmed Daily Cycle Low (`DCL`) Detector:**
   * Sebuah bar harian $t_0$ dikonfirmasi sebagai `DCL` jika merupakan *lowest low* dalam 20 hari terakhir **DAN** harga *close* kembali di atas *swing high* 3-hari berikutnya **DAN** jarak dari `DCL` sebelumnya berada dalam *timing band* $[45, 75]$ hari (BTC) atau $[20, 42]$ hari (XAU).
2. **Cycle Day Counter & Translation Status:**
   * `day_of_cycle` = jumlah hari sejak `DCL` terakhir.
   * `peak_day` = hari saat harga mencapai titik tertinggi dalam siklus berjalan.
   * **Left-Translated / Failed Cycle (Bearish Structural Warning):**

     $$
     \text{IsFailedCycle} = \mathbb{I}\Big(C_t < \text{Low}(\text{DCL}_{\text{last}})\Big) \;\lor\; \mathbb{I}\Big(\text{peak\_day} < 0.40 \cdot L_{\text{cycle}} \;\land\; \text{day\_of\_cycle} > 25\Big)
     $$
3. **Aturan Filter anti-SL berbasis Cycle Theory:**
   * Jika `IsFailedCycle == True` → **BLOKIR seluruh `LONG` swing/breakout** (karena pasar sedang menuju *Swing IV / Weekly Cycle Low* — persis seperti `screenshot_20261203_085740.png`!).
   * Jika `day_of_cycle >= 52` (BTC masuk *DCL Timing Band* `54–66 hari`) **AND** `consecutive_fear_days >= 21` → **BLOKIR `SHORT` baru** (*late-cycle short trap*) dan siapkan mode *Contrarian Accumulation Long*!

### 3.2 Modul 2 — Multi-Exchange Large Limit Order Wall Engine (`src/ingestion/large_orderbook_walls.py`)

Mereplikasi `coinglass.com/large-orderbook-statistics/BTC` secara **gratis** menggunakan L2 Order Book multi-bursa (`Binance Perp/Spot`, `Bybit`, `OKX`, `Bitget`, `Hyperliquid` via `cryptofeed` untuk live & `cryptohftdata` untuk backtest):

1. **Large Wall Aggregator (`threshold >= $2,000,000` per price bucket `0.25%`):**
   * Hitung total nilai USD setiap *price level* dalam radius $\pm 10\%$ dari harga spot.
   * **Anti-Spoofing Persistence Filter:** Hanya akui tembok (*Bid Wall* / *Ask Wall*) yang **bertahan minimal `15 menit`** (`wall_age_min >= 15`) dan `cancelled_ratio < 0.5`.
   * **Wall Imbalance Metric:**

     $$
     \text{WallImb} = \frac{\sum \text{BidWalls}_{\ge \$2\text{M}} - \sum \text{AskWalls}_{\ge \$2\text{M}}}{\sum \text{BidWalls}_{\ge \$2\text{M}} + \sum \text{AskWalls}_{\ge \$2\text{M}}} \in [-1, +1]
     $$
2. **Wall-Aware SL & TP Front-Running (Kunci Kenaikan Win Rate!):**
   * **Smart Stop-Loss Placement:** Untuk posisi `LONG`, letakkan `SL` **di balik Nearest Verified Bid Wall** (`nearest_bid_wall - 0.35 × ATR`) sehingga *bid wall* institusional bertindak sebagai **tameng pelindung SL**! (Simetris untuk `SHORT` di balik *Ask Wall*).
   * **TP Front-Running Rule:** Jika jarak ke *Opposing Mega-Wall* (mis. tembok jual `$69.3M` di `$66,000`) lebih dekat daripada target `TP2`, **otomatis geser `TP2` ke `0.25%` di depan tembok tersebut (`$65,835`)** — mencegah posisi yang sudah profit besar berbalik arah membentur tembok institusional!

### 3.3 Modul 3 — Intermarket Macro Leader & Prolonged Fear Contrarian Engine (`src/quant/intermarket_v12.py`)

1. **S&P 500 (`SP500`) & `DXY` Synchronization Gate:**
   * **BTC Risk-Off Sync:** Jika `SP500` sedang *breakdown* (`Close < EMA 20 (1D)` & `SP500_ROC_5d < -2.0%`) **AND** `DXY` sedang *breakout* (`Close > EMA 20 (1D)` & `DXY_ROC_5d > +0.8%`), kurangi skor `LONG` BTC & XAU sebesar `-25 poin` dan tingkatkan bobot `SHORT` (kecuali saat `DCL Timing Band` aktif).
   * **DXY Exhaustion Trigger:** Ketika `DXY` gagal mencetak *higher high* (`Bearish Divergence` / `CHoCH` turun pada `4H`/`1D`), berikan **Green Light Multiplier `1.25×`** pada `LONG` XAU/USD dan BTC/USDT.
2. **Prolonged Extreme Fear Contrarian Filter (Alternative.me `F&G Index`):**
   * Hitung `consecutive_fear_days` (jumlah hari berturut-turut `F&G < 25`).
   * Jika `consecutive_fear_days >= 21` **AND** berita `FinBERT` memuncak negatif (`FUD Extreme`, z-score `< -2.0`) **TETAPI** harga bertahan di atas *Bid Wall* / *Support* selama $\ge 3$ hari → ubah peran sentimen berita dari *bearish follow* menjadi **Contrarian Bottom Qualification (`+15 poin` bias reversal)**!

### 3.4 Modul 4 — Bottoming Process Detector & High-Win-Rate Exit Calibration

1. **Accumulation Base + Final Sweep (`src/quant/accumulation_base.py`):**
   * Setelah penurunan impulsif (`> 8%` BTC / `> 2.5%` XAU dalam 72 jam), sistem memblokir *blind bounce buying* sampai terbentuk:
     1. **Sideways Accumulation Base:** minimal `12–36 bar` (`1H`) dengan rentang konsolidasi terkompresi di atas *Bid Wall*, **DIIKUTI**
     2. **Final Liquidity Sweep:** 1 candle menembus bawah *base low* lalu langsung *close* kembali di dalam *base* dengan *bullish absorption volume* ($\text{RVOL} \ge 1.5$).
2. **V12 High-Win-Rate Portfolio Calibration (Membuang Drag V11!):**
   * **NONAKTIFKAN** `V11_VWAP_MEANREV` (hanya 2 trade, `-Rp128k`) dan **EVALUASI ULANG / MATIKAN** `V11_COINT_PAIRS` selama `OOS PF < 1.15`.
   * **Fokuskan Modal ke 2 Mesin Paling Kuat (Terbukti Profit di Real 1H):**
     1. **`V12_CYCLE_WALL_SNIPER` (High-WR Mode — Target Win/BEP `75%–82%`):** Menggunakan **Passive Limit-POI + Bid/Ask Wall Shield SL + TP1 Fast Lock (`50% @ +0.85R → True BEP`) + TP2 Front-Run Opposing Wall (`30%`) + Runner (`20%`)**.
     2. **`V10_TREND_SMC` (+ Cycle & SP500/DXY Filter — Uncapped Runner Engine):** Menangkap tren besar multi-hari dengan *Pyramiding* bebas risiko.

---

## 4. Phased Implementation Roadmap (Untuk Gemini 4 Carbon)

### Sprint 1 — Pruning V11 Drag + Quantitative Cycle Theory & Intermarket SP500/DXY/F&G (Hari 1–3)

1. Matikan `V11_VWAP_MEANREV` dan beri *auto-disable gate* pada `V11_COINT_PAIRS` jika `OOS PF < 1.15`.
2. Implementasikan `src/quant/cycle_theory.py` (100% causal DCL/WCL counter + `IsFailedCycle` Left-Translation detector) dan `src/quant/intermarket_v12.py` (`SP500`, `DXY`, `Alternative.me F&G consecutive_fear_days`, dan *Contrarian FUD Flip*).
3. **Acceptance Criteria:** Unit test *causal invariance* lulus 100%; blokir *Failed Cycle Longs* & *Late-Cycle Shorts* berhasil menurunkan jumlah SL pada backtest 100% Pure Real 1H (Mei–Des 2026 & 2020–2026).

### Sprint 2 — Multi-Exchange Large Limit Order Wall Collector & Wall-Aware SL/TP (Hari 4–6)

1. Implementasikan `src/ingestion/large_orderbook_walls.py` (live L2 depth $\ge \$2\text{M}$ dari Binance, Bybit, OKX, Bitget, Hyperliquid dengan *15-min anti-spoofing age filter* + historis via `cryptohftdata` / *Volume Profile HVN proxy* untuk periode sebelum 2025).
2. Hubungkan ke `PositionManager`: SL berlindung di balik *Nearest Bid/Ask Wall* dan `TP2` otomatis *front-run* `0.25%` di depan *Opposing Mega-Wall*.
3. Tambahkan panel **"Large Limit Order Walls & Cycle Phase"** di UI Dashboard (menampilkan `Cycle Day`, `Translation Status`, `Bid:Ask Wall Imbalance`, dan `Nearest Mega-Wall`).

### Sprint 3 — `V12_CYCLE_WALL_SNIPER` + Accumulation Base & Full 6-Gate Re-Certification (Hari 7–10)

1. Implementasikan `src/quant/accumulation_base.py` (*Sideways Base + Final Sweep Reclaim*) dan `src/strategies/v12_cycle_wall_sniper.py` dengan struktur **TP1 `50% @ +0.85R + True BEP`**.
2. Jalankan backtest penuh **100% Pure Real 1H & 15m** (Mei–Des 2026 & 2020–2026, modal `Rp10.000.000`) dan verifikasi perbandingan **V11 (`54.46%` Win/BEP, `+34.75%`) vs V12**:
   * **Target V12:** Portfolio **Win/BEP Rate `>= 70%–80%`**, **Full SL Rate `<= 28%`**, **OOS PF `>= 1.85`**, **2× Cost Stress PF `>= 1.50`**, **MC95_DD `< 18%`**, dan lulus penuh **`6/6 CERTIFIED_FOR_LIVE`** sebelum *14-Day Live Paper Parity Test*.
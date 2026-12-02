# PRD & Technical Blueprint v3: Institutional Investor Workflow, Dynamic BEP/SL/TP Engine & Multi-Year Capital Backtester (`rt-market`)

**Document Version:** 3.0\
**Target Repository:** `https://github.com/xDzaky/rt-market` (Referensi commit terakhir: `d26e8150cf0b362a064833de322a8fecce282e03`)\
**Target Coding Agent:** **Gemini 4 Carbon**\
**Focus:** Validasi alur analisis investor/trader profesional, mekanisme manajemen posisi (**SL, Partial TP, True BEP, Trailing Stop**), **Multi-Year Historical Backtesting Engine (2020–2026)** dengan data pasar nyata, serta **Multi-Currency Capital Simulator (IDR/USD, mis. Modal Rp10.000.000)** dengan proteksi realistis.

*(Catatan Akses Audit: Sistem di sesi ini tidak diizinkan mengakses halaman GitHub secara langsung, sehingga isi diff commit `d26e8150cf0b362a064833de322a8fecce282e03` belum dapat dibaca langsung. Bagian 1 menyediakan skrip verifikasi otomatis agar kamu atau Gemini 4 Carbon dapat langsung menguji apakah perbaikan P0 pada commit tersebut sudah lolos 100%.)*

---

## 1. Automated Verification Checklist untuk Commit `d26e8150`

Sebelum menambah fitur baru, wajib jalankan 5 pemeriksaan ini pada commit `d26e8150cf0b362a064833de322a8fecce282e03` untuk memastikan sistem benar-benar *real-time* dan bebas *bug* P0:

| Check ID | Objek Uji | Kriteria Lulus (PASS) | Kriteria Gagal (FAIL — Wajib Fix) |
| :---: | :--- | :--- | :--- |
| **CHK-01** | **Live Price Sanity (XAU & BTC)** | Harga `XAU/USD` di API cocok dalam toleransi `±0.5%` terhadap TradingView/broker live, dan `timestamp_utc` tertinggal `< 2 × timeframe`. | Harga masih di kisaran mock `$2,643` atau status hijau `WS STREAM LIVE` tetap menyala saat API key kosong/offline. |
| **CHK-02** | **HTF–LTF Consistency** | `15m`, `1H`, `4H`, `1D`, `1W` di-resample dari satu sumber OHLCV kanonis; jika harga di atas EMA 50 & EMA 200 di HTF, `HTF EMA Bias > 0`. | Chart bullish tajam di atas semua MA tetapi `HTF EMA + SuperTrend` bernilai negatif (`-0.74`). |
| **CHK-03** | **Live News & Blackout Calendar** | Setiap headline FinBERT berasal dari RSS/API live dengan `source_url` valid dan `published_at_utc` aktual; jadwal FOMC/CPI/PCE/NFP sesuai tanggal rilis resmi. | Headline statis bertolak belakang dengan angka FRED, atau CPI & Core PCE muncul di tanggal/menit yang sama. |
| **CHK-04** | **Signal Polarity & RankIC** | `RankIC` pada data historis riil bernilai positif (`> +0.02`) dan `Win Rate` realistis (`35%–60%`) dengan *Profit Factor* `> 1.1`. | `RankIC < 0`, `Win Rate 0%`, atau `Sortino` mentok di `-20.00` akibat *sign inversion* atau sampel `< 30` trade. |
| **CHK-05** | **No Intra-Bar Repainting** | Sinyal `BUY`/`SELL` hanya terkunci setelah *candle close* (`bar.is_closed == True`) dan *swing pivot* SMC memakai konfirmasi lag $L$ bar. | Sinyal berkedip berubah-ubah di tengah candle berjalan atau melihat data masa depan saat backtest. |

---

## 2. Validasi Alur Analisis Investor & Trader Profesional

Alur yang kamu rancang—**Baca News & Kalender → Analisis Higher Timeframe → Cek Fundamental/On-Chain → Cari Peluang Entry Menitan (LTF) → Pasang SL, TP, dan BEP sesuai Kondisi Market**—**SUDAH SESUAI** dengan standar *Top-Down Multi-Factor Desk* yang dipakai analis institusional.

Agar alur tersebut bekerja konsisten di kondisi pasar nyata (tidak terjebak *noise* 5–15 menit), sistem harus membedakan **peran setiap lapisan waktu** secara ketat:

### 2.1 Arsitektur 5-Tahap Alur Investor (Decision Funnel)

1. **Tahap 1 — Macro & News Regime Gate (Horizon: Mingguan–Harian + Intraday Event):**
   * **Tugas:** Menentukan apakah pasar sedang dalam kondisi *risk-on*, *risk-off*, atau *event blackout*.
   * **Aturan:** Jika ada rilis `HIGH_IMPACT` (FOMC, CPI, Core PCE, NFP) dalam `[T - 30m, T + 15m]`, **hentikan seluruh entry baru** (`BLACKOUT_MODE`). Jika sudah ada posisi terbuka yang profit, aktifkan *tight trailing* atau kunci BEP.
2. **Tahap 2 — Higher Timeframe (HTF) Directional Bias (`1W`, `1D`, `4H`):**
   * **Tugas:** Mengunci arah utama (*Directional Filter*). Investor/trader disiplin **tidak melawan arus utama** kecuali dengan ukuran posisi kecil (*counter-trend cap*).
   * **Aturan:**
     * `1D` & `4H` Bullish + Fundamental/On-Chain mendukung → **Mode Long-Only** pada LTF (`5m`/`15m`/`1H`).
     * `1D` & `4H` Bearish + Fundamental/On-Chain mendukung → **Mode Short-Only** pada LTF.
     * `1D` vs `4H` bertolak belakang (transisi/konsolidasi) → turunkan ukuran risiko menjadi `50%` atau tunggu *breakout* struktur (`CHoCH`/`BOS`).
3. **Tahap 3 — Market Regime Classification (Trending vs. Ranging vs. High-Vol Shock):**
   * Sistem wajib mengenali **kondisi pasar saat ini** sebelum memilih strategi SL/TP/BEP:
     * **Trending Regime** ($\text{ADX}_{14} > 25$ & *SuperTrend* searah): Gunakan *breakout/pullback entry*, target TP lebih lebar ($2.5R\text{–}3.5R$), dan *trailing stop*.
     * **Ranging / Mean-Reverting Regime** ($\text{ADX}_{14} < 20$ & harga bolak-balik di sekitar VWAP): Hindari *breakout* palsu; hanya entry di batas *Supply/Demand Order Block* atau *Value Area High/Low* dengan target konservatif ($1.5R\text{–}2.0R$).
     * **Volatility Shock** ($\text{ATR}_{14} > 2.2 \times \text{SMA}_{50}(\text{ATR}_{14})$): Perlebar SL berbasis ATR dan potong ukuran posisi otomatis agar risiko rupiah/dolar tetap konstan.
4. **Tahap 4 — Tactical Entry Trigger (`5m` / `15m` / `1H` — Peluang Menitan):**
   * Entry hanya terpicu saat **candle tertutup (`is_closed == True`)** memenuhi konfluensi:
     * Searah Bias HTF + SMC Structure (`BOS`/`CHoCH` atau *retest Order Block / VWAP*).
     * Konfirmasi Momentum (RSI keluar dari zona jenuh / MACD histogram berbalik searah).
     * Konfirmasi Volume/Flow (`RVOL > 1.2` di XAU, atau `CVD` searah & Funding Rate tidak ekstrem di BTC).
     * Lolos *Time Machine Monte Carlo Gate* ($E[R] > 0.05$).
5. **Tahap 5 — Active Trade Lifecycle Management (SL → Partial TP → True BEP → Trailing):**
   * Begitu entry tereksekusi, posisi dikelola otomatis oleh *state machine* posisi hingga tertutup penuh.

---

## 3. Manajemen Posisi Adaptif: SL, Partial TP, True BEP & Trailing Stop

Kesalahan paling umum dalam otomasi **BEP (Breakeven Point)** adalah menggeser SL terlalu cepat ke harga entry pas (`entry + 0`), sehingga posisi mati terkena *spread* atau *retest* wajar sebelum harga melanjut ke target.

### 3.1 Formulasi Matematis True BEP (Memasukkan Biaya Transaksi)

Harga BEP sejati harus menutup seluruh *round-trip cost* (spread + komisi + slippage):

$$
P_{\text{BEP}} = P_{\text{entry}} + \text{side} \cdot \Big(\text{Spread}_{\text{est}} + 2 \cdot c_{\text{fee}} \cdot P_{\text{entry}} + 0.10 \cdot \text{ATR}_{14}\Big)
$$

dengan $\text{side} = +1$ untuk `LONG` dan $-1$ untuk `SHORT`.

### 3.2 Aturan State Machine Posisi (Menyesuaikan Kondisi Market)

| State Posisi | Kondisi Pemicu (Trigger) | Aksi Otomatis Sistem | Alasan Praktisi |
| :--- | :--- | :--- | :--- |
| **`OPEN_INITIAL`** | Entry tereksekusi pada *bar close*. | Pasang `SL_init` di swing structure / $k_{\text{SL}} \cdot \text{ATR}_{14}$ ($k_{\text{SL}} = 1.5$ XAU, $2.0$ BTC). | Memberi ruang napas agar tidak terkena *noise* normal. |
| **`BEP_ARMED`** | Profit mencapai **`+1.0R`** (Trending) atau **`+0.8R`** (Ranging) **ATAU** terbentuk `BOS` baru searah di LTF. | Tutup parsial **`40%`** posisi di `TP1`, geser SL sisa `60%` posisi ke **`P_BEP`**. | Mengunci profit realisasi + membuat sisa posisi **bebas risiko (*risk-free*)**. |
| **`TP2_PARTIAL`** | Profit mencapai **`+2.0R`** (Ranging: tutup `100%`) atau **`+2.2R`** (Trending). | Tutup parsial **`40%`** lagi di `TP2`; geser SL sisa `20%` ke `+1.0R`. | Mengamankan mayoritas keuntungan sebelum potensi pembalikan sesi. |
| **`RUNNER_TRAIL`** | Sisa **`20%`** posisi pada rezim *Trending*. | Aktifkan *Trailing Stop* mengikuti `SuperTrend(10, 3)` atau `2.0 × ATR` dari *peak price*. | Menangkap tren besar (*fat-tail runners*) di Gold & BTC. |
| **`TIME_STOP`** | Posisi tidak mencapai `+0.5R` setelah $T_{\max}$ bar (mis. 16 bar `15m` = 4 jam) atau menjelang *rollover* XAU `20:55 UTC`. | Tutup posisi di harga pasar (*scratch trade*) atau perketat SL ke `0.5 × ATR`. | Modal tidak macet di pasar *choppy* dan terhindar dari lonjakan spread *rollover*. |

---

## 4. Fitur Balance / Capital Simulator (Contoh: Modal Rp10.000.000) & Realitas Kuantitatif

### 4.1 Kejujuran Praktisi tentang Target Profit pada Modal Rp10 Juta

Dalam analisis pasar profesional, **sistem tidak boleh dipaksa atau dijanjikan "pasti profit dalam beberapa trade"** (misalnya dengan *martingale*, menaikkan leverage ekstrem, atau *curve-fitting* parameter), karena pendekatan tersebut secara matematis berujung pada *margin call*.

Yang harus dibangun adalah **Expectancy-Driven Compounding Engine**:

$$
\text{Expectancy } E[R] = \big(W \cdot \bar{R}_{\text{win}}\big) - \big((1 - W) \cdot \bar{R}_{\text{loss}}\big) - C_{\text{cost\_in\_R}}
$$

* Dengan target realistis Win Rate $W = 48\%$, rata-rata menang $\bar{R}_{\text{win}} = 2.0R$, rata-rata kalah $\bar{R}_{\text{loss}} = 1.0R$, dan biaya $C = 0.06R$, maka $E[R] = +0.38R$ per trade.
* Pada risiko `1.0%` per trade (`Rp100.000` dari modal `Rp10.000.000`), ekspektasi pertumbuhan rata-rata adalah `+0.38%` per trade (secara statistik baru terlihat stabil di atas **30–100 trade**, bukan 2–3 trade tunggal).

### 4.2 Spesifikasi Fitur Set Balance (IDR / USD) & Lot Floor Guard

Pengguna dapat mengatur modal awal langsung di UI & Backtester (`initial_balance`, `currency: "IDR" | "USD"`, `fx_rate_usd_idr`, `risk_per_trade_pct`, `max_leverage`):

1. **Konversi Ekuitas:**

   $$
   E_{\text{USD}} = \begin{cases} E_{\text{input}} & \text{jika USD} \\ E_{\text{input}} / \text{FX}_{\text{USD/IDR}} & \text{jika IDR (mis. Rp10.000.000 / 16.000 = \$625.00)} \end{cases}
   $$
2. **Perhitungan Ukuran Posisi Presisi (Fixed Fractional):**

   $$
   \text{RiskUSD} = E_{\text{USD}} \cdot r, \quad \text{Units} = \frac{\text{RiskUSD}}{|P_{\text{entry}} - P_{\text{SL}}|}
   $$
3. **Asset-Specific Minimum Lot Guard (Sangat Penting untuk Modal Rp10 Juta / \~\$625):**
   * **XAU/USD (Spot Gold):**
     * `1.00 Standard Lot` = `100 oz`, `0.01 Micro Lot` = `1 oz`.
     * Pada `0.01 lot` (1 oz), jika jarak SL adalah `$10` (umum di 15m/1H saat harga `$3,600`), maka risiko minimum adalah `$10.00` (`1.60%` dari `$625`). Jika jarak SL adalah `$25` (di 4H), risiko 0.01 lot mencapai `$25.00` (`4.0%` dari `$625` — terlalu berisiko!).
     * **Aturan Guard:** Jika `min_lot_risk_pct > max_allowed_risk_pct` (mis. `> 2.0%`), sistem wajib memblokir order atau memberi status **`CAPITAL_GUARD_WARNING`** (menyarankan pakai akun *cent/nano* `0.001 lot` atau timeframe eksekusi lebih ketat).
   * **BTC/USDT (Crypto Spot / Perp):**
     * Mendukung pecahan hingga `0.0001 BTC`, sehingga modal Rp10 juta (`$625`) dapat memakai risiko presisi `0.5%–1.0%` (`$3.12–$6.25`) di semua timeframe tanpa melanggar batas risiko.
4. **Compounding & Drawdown Throttling:**
   * **Dynamic Compounding:** `RiskUSD` dihitung ulang dari *current equity* setiap kali trade selesai.
   * **Drawdown De-Risking:** Jika *equity* turun `> 5%` dari *peak*, turunkan risiko otomatis menjadi setengahnya (`0.5 × r`) hingga *equity* mencetak *all-time high* baru.

---

## 5. Arsitektur Multi-Year Historical Backtesting Engine (2020–2026)

Agar kamu bisa melakukan *backtest* dari chart tahun-tahun sebelumnya secara cepat, akurat, dan bebas *overfitting*, sistem wajib meninggalkan data sintetis dan mengintegrasikan **Historical Data Lake (Parquet + DuckDB)** beserta **Walk-Forward Validation Engine**.

### 5.1 Sumber Data Historis Multi-Tahun (Gratis & Terverifikasi)

| Aset | Rentang Historis | Repositori / Sumber Data | Format & Keunggulan |
| :--- | :--- | :--- | :--- |
| **XAU/USD** | **2020 – 2026** (tersedia s.d. 2004) | [Nosvemos/dukascopy-go](https://github.com/Nosvemos/dukascopy-go) (`pip install "dukascopy-go[pandas]"`) | Unduh paralel \~100x lebih cepat langsung ke **Parquet**, menyertakan **bid/ask spread asli** & *tick count*. Alternatif Python murni: [keyhankamyar/TickVault](https://github.com/keyhankamyar/TickVault) atau [saleem-latif/duka-data](https://github.com/saleem-latif/duka-data). |
| **BTC/USDT** | **2017 – 2026** (Spot & USD-M Perp) | [binance/binance-public-data](https://github.com/binance/binance-public-data) (`https://data.binance.vision/`) via [ZhaorongDai/binance-data-downloader](https://github.com/ZhaorongDai/binance-data-downloader) (`pip install binance-data-downloader`) | Data klines resmi `1m`, `5m`, `15m`, `1h`, `4h`, `1d` + `aggTrades` + `fundingRate` historis tanpa batas rate-limit REST. |
| **Macro Point-in-Time** | **2015 – 2026** | [mortada/fredapi](https://github.com/mortada/fredapi) (`get_series_as_of_date` / ALFRED) + [Mcamin/cftc-cot](https://github.com/Mcamin/cftc-cot) | Mengambil nilai *vintage* makro sesuai tanggal rilis historis agar bebas *revision look-ahead bias*. |

### 5.2 Walk-Forward Optimization & Anti-Overfitting Protocol

Mengacu pada standar kuantitatif Marcos López de Prado ([Publications](https://quantresearch.org/Publications.htm); [Walk-Forward Validation Framework](https://arxiv.org/html/2512.12924v1)):

1. **Regime-Segmented Multi-Year Replay:** Backtest minimal mencakup 4 rezim berbeda:
   * `2020–2021`: QE Liquidity Boom & Bull Market.
   * `2022`: Aggressive Fed Rate Hikes & Crypto Bear Market.
   * `2023`: Sideways / Transition Regime.
   * `2024–2026`: Gold Breakout & Spot BTC ETF Institutional Era.
2. **Rolling Walk-Forward Analysis (WFA):**
   * Setiap jendela: **12 bulan In-Sample (kalibrasi)** → **3 bulan Out-of-Sample (pengujian murni)**, digeser maju per 3 bulan hingga akhir 2026.
   * Hanya metrik **Out-of-Sample (OOS)** gabungan yang ditampilkan sebagai kinerja resmi strategi.
3. **Realistic Execution Friction Model:**
   * **XAU/USD:** Spread variabel (atau default `20–30 cents` / `~2.5 bps` + `0.5 bps` slippage; `3×` lebih lebar pada sesi *rollover* 21:00–22:00 UTC).
   * **BTC/USDT:** Maker/Taker fee `0.04%–0.05%` per sisi (`8–10 bps` round-trip) + funding rate aktual tiap 8 jam untuk posisi Perp yang menginap.
4. **Intrabar Fill Resolution Rule (Anti-Optimistic Bias):**
   * Jika dalam satu bar historis `High` menyentuh `TP` **dan** `Low` menyentuh `SL` sekaligus, simulator **WAJIB** menggunakan data sub-timeframe (`1m` bar) untuk menentukan mana yang tersentuh lebih dulu — atau secara konservatif mengasumsikan **`SL` kena lebih dulu** (*worst-case fill*) jika `1m` tidak tersedia.

---

## 6. Programming Specifications & API Contracts (v3 Additions)

### 6.1 Modul Baru yang Ditambahkan ke `rt-market`

```text
src/
├── data_lake/
│   ├── download_xau_dukascopy.py   # CLI unduh multi-tahun XAU/USD (2020-2026) ke data/parquet/
│   ├── download_btc_binance.py     # CLI unduh multi-tahun BTC/USDT (2020-2026) dari Binance Vision
│   └── loader_duckdb.py            # Query cepat OHLCV multi-timeframe & resample kanonis
├── execution/
│   ├── position_manager.py         # State machine: OPEN -> BEP_ARMED -> TP2 -> RUNNER_TRAIL -> CLOSED
│   └── capital_sizer.py            # Konversi IDR/USD, Fixed-Fractional, Micro-Lot Floor Guard, DD Throttle
└── backtest/
    ├── multiyear_engine.py         # Event-driven bar-by-bar backtester (SL/TP/BEP/Fee/Funding)
    ├── walk_forward.py             # Rolling WFA (12m IS / 3m OOS) & Factor Ablation RankIC
    └── report_metrics.py           # Equity Curve (IDR & USD), CAGR, Sharpe, Sortino, MaxDD, Calmar, Expectancy
```

### 6.2 Pydantic v2 Schemas untuk Backtester & Capital Config (`src/core/schemas.py`)

```python
from datetime import datetime
from typing import List, Literal, Optional
from pydantic import BaseModel, Field

class CapitalConfig(BaseModel):
    initial_balance: float = Field(10_000_000.0, gt=0)
    currency: Literal["IDR", "USD"] = "IDR"
    usd_idr_rate: float = Field(16_000.0, gt=0)
    risk_per_trade_pct: float = Field(1.0, ge=0.25, le=2.0)
    max_daily_loss_pct: float = Field(2.0, ge=0.5, le=5.0)
    max_trades_per_day: int = Field(3, ge=1, le=10)
    allow_micro_lot_override: bool = False  # False = blokir jika 0.01 lot XAU > 2% risk

class BEPConfig(BaseModel):
    trigger_r_multiple: float = 1.0         # Geser BEP setelah +1.0R
    partial_close_tp1_pct: float = 0.40     # Tutup 40% di TP1
    partial_close_tp2_pct: float = 0.40     # Tutup 40% di TP2
    tp2_r_multiple: float = 2.2
    bep_atr_buffer: float = 0.10            # Buffer ekstra di atas fee/spread
    time_stop_bars: int = 16                # Max bar menunggu progres

class MultiYearBacktestRequest(BaseModel):
    asset: Literal["XAU/USD", "BTC/USDT"]
    timeframe: Literal["15m", "1h", "4h"] = "1h"
    start_date: str = "2020-01-01"
    end_date: str = "2026-12-01"
    capital: CapitalConfig = CapitalConfig()
    bep_rules: BEPConfig = BEPConfig()
    walk_forward: bool = True

class TradeRecord(BaseModel):
    trade_id: int
    entry_time: datetime
    exit_time: datetime
    side: Literal["LONG", "SHORT"]
    regime: Literal["TRENDING", "RANGING", "HIGH_VOL"]
    entry_price: float
    sl_price: float
    bep_triggered: bool
    exit_reason: Literal["SL", "BEP", "TP1_TP2", "TRAILING_STOP", "TIME_STOP"]
    units: float
    gross_pnl_usd: float
    fees_usd: float
    net_pnl_usd: float
    net_pnl_idr: float
    r_multiple: float
    equity_after_idr: float

class BacktestSummary(BaseModel):
    asset: str
    period: str
    initial_balance_idr: float
    final_balance_idr: float
    net_return_pct: float
    cagr_pct: float
    total_trades: int
    win_rate_pct: float
    bep_rate_pct: float
    profit_factor: float
    expectancy_r: float
    sharpe_ratio: float
    sortino_ratio: float
    max_drawdown_pct: float
    oos_rank_ic: float
    yearly_breakdown: dict  # { "2020": {...}, "2021": {...}, ..., "2026": {...} }
```

### 6.3 Endpoint API & Fitur UI Dashboard Baru

* `POST /api/v1/backtest/run` — Menerima `MultiYearBacktestRequest` (termasuk input **Modal IDR/USD**, rentang tahun, dan toggle BEP/Trailing), mengembalikan `BacktestSummary` + seri **Equity Curve (IDR & USD)** + tabel `TradeRecord` yang bisa diklik untuk langsung menyorot titik *entry/BEP/exit* di chart historis.
* **UI Panel Baru — "Capital & Backtest Lab":**
  * Input **Modal Awal** (default `Rp 10.000.000` dengan tombol cepat `IDR` / `USD` dan *risk %* slider `0.5%–1.5%`).
  * **Date Range Picker Multi-Tahun** (`1Y`, `3Y`, `5Y`, `2020–2026`, atau *Custom Range*).
  * **Interactive Historical Chart Replay:** Menampilkan candle historis dengan penanda visual `BUY/SELL`, garis `SL`, garis `BEP Triggered`, `TP1/TP2`, serta *Equity Curve* dalam Rupiah dan Dolar.
  * **Yearly Performance Table:** Memecah profit, *win rate*, *BEP count*, dan *Max DD* per tahun (2020, 2021, 2022, 2023, 2024, 2025, 2026) agar kamu langsung melihat di rezim tahun mana strategi kuat atau lemah.

---

## 7. Phased Implementation Roadmap (Untuk Gemini 4 Carbon)

### Sprint 1 — Verifikasi Commit `d26e8150` & Historical Data Lake (Hari 1–3)

1. Jalankan 5 verifikasi di Bagian 1 (`CHK-01` s.d. `CHK-05`) dan perbaiki bug P0 yang masih tersisa pada commit `d26e8150`.
2. Bangun `src/data_lake/download_xau_dukascopy.py` ([dukascopy-go](https://github.com/Nosvemos/dukascopy-go)) dan `download_btc_binance.py` ([binance-data-downloader](https://github.com/ZhaorongDai/binance-data-downloader)) untuk mengunduh data nyata `2020–2026` ke format Parquet lokal + `loader_duckdb.py`.
3. **Acceptance Criteria:** Query DuckDB untuk 6 tahun data `15m`/`1H` XAU/USD dan BTC/USDT selesai dalam `< 1 detik` tanpa *missing gaps* atau data sintetis.

### Sprint 2 — Adaptive Trade Lifecycle (SL, Partial TP, True BEP, Trailing) & Capital Sizer IDR/USD (Hari 4–6)

1. Implementasikan `src/execution/position_manager.py` (state machine `OPEN_INITIAL` → `BEP_ARMED` → `TP2_PARTIAL` → `RUNNER_TRAIL` → `TIME_STOP`) dengan rumus `P_BEP` memperhitungkan spread + komisi + `0.1 × ATR`.
2. Implementasikan `src/execution/capital_sizer.py` lengkap dengan konversi `IDR ↔ USD`, *Fixed-Fractional Sizing*, **XAU Micro-Lot Floor Guard** (khusus modal kecil seperti Rp10 juta), dan *Drawdown De-Risking*.
3. **Acceptance Criteria:** Unit test memverifikasi posisi `BEP` selalu menghasilkan `net_pnl >= 0` setelah fee, dan simulasi modal `Rp10.000.000` tidak pernah melanggar batas *max risk per trade* maupun *daily loss limit*.

### Sprint 3 — Multi-Year Backtester & Walk-Forward Diagnostics (Hari 7–10)

1. Implementasikan `src/backtest/multiyear_engine.py` dengan *worst-case intrabar SL/TP fill resolution* (atau sub-bar `1m`) serta *realistic spread/fee/funding model*.
2. Implementasikan `src/backtest/walk_forward.py` (rolling `12m IS / 3m OOS` + *Factor Ablation RankIC* per indikator).
3. Jalankan uji penuh pada **XAU/USD & BTC/USDT (2020–2026)** dengan modal awal `Rp10.000.000` (`1%` risk) dan pastikan `OOS Profit Factor > 1.2`, `OOS RankIC > +0.02`, dan `Max Drawdown < 15%` sebelum parameter dikunci.

### Sprint 4 — Dashboard "Capital & Backtest Lab" UI Integration (Hari 11–13)

1. Tambahkan endpoint `POST /api/v1/backtest/run` dan panel UI interaktif untuk set balance (`Rp 10.000.000` / USD), pilih rentang tahun, lihat *Equity Curve*, *Yearly Breakdown*, serta penanda `Entry / SL / BEP / TP` langsung pada chart historis.
2. **Acceptance Criteria:** Pengguna dapat mengubah modal awal (mis. Rp10 juta → Rp50 juta) dan rentang tahun langsung dari browser, lalu mendapatkan hasil *backtest* deterministik dalam `< 5 detik`.
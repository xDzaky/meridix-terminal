# Audit Report & v2 Upgrade Plan: `xDzaky/rt-market` (Live Data Fix, Quant Debugging, SMC & `day-trader-skill` Integration)

**Document Version:** 2.0\
**Target Repository:** `https://github.com/xDzaky/rt-market`\
**Target Coding Agent:** **Gemini 4 Carbon**\
**Reference Integration:** [jakeschincariol/day-trader-skill](https://github.com/jakeschincariol/day-trader-skill) (MIT, Python stdlib)\
**Audit Basis:** Perbandingan forensik antara *screenshot* aplikasi `rt-market` (`2026-12-01 16:26:40 UTC`), chart live TradingView `XAUUSD 15m` (`2026-12-01 23:27:30 UTC+7` / `16:27:30 UTC`), serta analisis arsitektur [day-trader-skill](https://github.com/jakeschincariol/day-trader-skill). *(Catatan: Crawler web tidak dapat membaca langsung isi file mentah di URL repositori `xDzaky/rt-market`, sehingga seluruh temuan kode berfokus pada anomali yang terverifikasi dari output runtime UI & spesifikasi modul yang perlu diperiksa di backend.)*

---

## 1. Executive Audit Summary: Temuan Kritis dari Perbandingan Runtime vs TradingView

Secara arsitektur UI dan struktur fitur, implementasi `rt-market` sudah sangat rapi dan mengikuti blueprint PRD v1. Namun, pengujian silang terhadap pasar aktual di TradingView mengungkap **4 bug kritis (P0)** yang membuat sinyal dan *backtest* saat ini **belum layak dipakai untuk keputusan trading**:

| Severity | Area | Temuan di `rt-market` (Image 1) | Realitas Pasar / Standar Valid (Image 2) | Dampak |
| :---: | :--- | :--- | :--- | :--- |
| **P0** | **Live Price Feed (XAU/USD)** | Reference Price **`$2,643.18`**, chart naik kuat (\~2,580 → 2,645), status badge hijau **`WS STREAM LIVE`**. | Harga live TradingView `XAUUSD` adalah **`$3,601.905`** (`-0.68%`), sedang **turun tajam** dari \~\$3,668 ke \~\$3,602. | **Selisih \~\$958.72 (-26.6%)** & arah tren terbalik 180°. Sistem jelas jatuh ke *mock/synthetic generator* tanpa peringatan UI. |
| **P0** | **Backtest Engine & Signal Polarity** | XAU: **Sharpe `-5.26`**, **Win Rate `0.0%`**, **PF `0.00`**, **RankIC `-0.098`**. BTC: **Sharpe `-9.14`**, **Win Rate `25.0%`**, **RankIC `-0.096`**. | *RankIC* negatif dan *Sortino* mentok di `-20.00` di kedua aset menandakan sinyal berlawanan arah, *over-tight SL* di 15m, atau *backtest* dijalankan pada data sintetis *random-walk*. | Strategi saat ini secara matematis merugi konsisten (*anti-predictive*). |
| **P0** | **Internal Trend Contradiction** | Harga di chart (`$2,643.18`) berada **di atas** EMA 50, EMA 200, VWAP, dan SuperTrend hijau, tetapi panel kiri menulis **`HTF EMA Bias: -0.60`** dan **`HTF EMA + SuperTrend: -0.74`**. | Jika harga dan SuperTrend di atas semua MA pada basis data yang konsisten, HTF dan LTF tidak boleh terputus atau terbalik tandanya. | Indikasi *HTF bars* digenerate dari seri sintetis terpisah atau ada *sign-inversion bug* pada rumus trend. |
| **P1** | **Mock News & Impossible Blackout Calendar** | Macro menunjukkan **Real Yield naik (`+0.13`) & USD menguat (`+1.96%`)**, tetapi headline FinBERT justru bertuliskan *"real yields edge lower"* & *"softer DXY"*. Kalender blackout menumpuk FOMC, CPI, Core PCE, dan NFP sekaligus pada 1–3 Des 2026. | Berita live wajib sinkron dengan kondisi pasar riil dan memiliki URL sumber; CPI dan Core PCE tidak pernah rilis di hari & menit yang sama. | *News score* (`+0.33`) dan *blackout gate* tidak akurat untuk kondisi live. |
| **P2** | **Technical & Risk Gaps** | Belum ada deteksi **Smart Money Concepts (BOS/CHoCH/Order Block)** seperti di chart TradingView kamu, belum ada **Pre-Trade Monte Carlo Odds**, dan belum ada **Daily Loss / Max Trades Firewall**. | Di TradingView (Image 2), kamu memakai **LuxAlgo SMC** untuk membaca struktur (`CHoCH` bearish → `Strong Low`). | Engine belum mencerminkan cara baca struktur harga dan proteksi risiko harian yang lengkap. |

---

## 2. Evaluasi Repositori `jakeschincariol/day-trader-skill`

Repositori [jakeschincariol/day-trader-skill](https://github.com/jakeschincariol/day-trader-skill) adalah paket 11 *AI agent skills* (lisensi MIT, Python standard-library tanpa `pip install`) yang dirancang khusus untuk **day trading saham AS** menggunakan data publik (Yahoo Finance, Nasdaq Trader, SEC EDGAR, House Clerk).

**Catatan Penting Sebelum Adopsi:** Berdasarkan analisis [OrcaRouter](https://www.orcarouter.ai/blog/claude-day-trader-skill-what-it-actually-does) dan dokumentasi repositorinya, `day-trader-skill` **tidak memublikasikan bukti profitabilitas/backtest live**, fitur `trader-entry`-nya masih **long-side only**, dan sumber Yahoo Finance memiliki *delay*. Karena itu, **jangan meng-copy mentah-mentah** untuk XAU/BTC—ambil **pola arsitektur & modul matematis terbaiknya** lalu adaptasikan untuk pasar 24/5 (Gold) dan 24/7 (BTC) dua arah (*Long & Short*).

### Matriks Adopsi: Adopt vs. Adapt vs. Skip

| Skill di `day-trader-skill` | Keputusan | Alasan & Cara Implementasi di `rt-market` |
| :--- | :---: | :--- |
| **`trader-timemachine`** | **ADOPT + ADAPT** | **Fitur paling bernilai.** Replays 10.000 jalur sesi ke depan menggunakan *empirical block-bootstrap* dari bar `5m`/`15m` historis aset itu sendiri (60 hari terakhir, *deterministic seed*) untuk menghitung probabilitas objektif `P(TP1 First)`, `P(SL First)`, `P(Open at Horizon)`, dan `Expected R`. Adaptasikan untuk sesi London–NY (XAU) dan rolling 4H/12H (BTC). |
| **`trader-entry`** | **ADOPT + ADAPT** | Adopsi **Completed-Bar Entry State Machine** (`WAITING` → `TRIGGERED` → `EXPIRED` → `BLACKOUT`) yang hanya memicu sinyal pada **candle tertutup** (anti-*repainting*), plus **Opening Range Breakout (ORB)** 15m/30m untuk London Open (`07:00 UTC`) dan NY Open (`12:30/13:30 UTC`). Wajib diperluas menjadi **Long & Short simetris**. |
| **`trader-risk` & `trader-budget`** | **ADOPT** | Tambahkan **Hard Pre-Trade Risk Firewall** di atas ATR sizing: cek *Max Loss per Trade*, **Daily Loss Limit** (mis. `-2.0%`), **Max Trades per Day** (mis. 3/aset), **Consecutive Loss Cooldown**, *Entry Session Window*, dan minimum R:R ($\ge 1:2$). |
| **`trader-exit` & `trader-alerts`** | **ADOPT + ADAPT** | Kunci rencana exit sebelum entry (`SL`, `TP1`, `TP2`, `Trailing`) plus aturan **Time-Stop / Session Flatten** (khusus XAU: peringatan/opsi *flatten* sebelum pelebaran spread *daily rollover* pukul `21:00 UTC`). |
| **Offline Fixture Test Suite** | **ADOPT** | Ganti unit test berbasis data sintetis dengan **frozen real-market fixtures** (60 hari bar `5m`/`15m` nyata XAU/USD dan BTC/USDT) agar `pytest` deterministik dan memvalidasi angka riil. |
| **`trader-scanner`** | **ADAPT (Ringan)** | Karena fokus `rt-market` hanya 2 aset (XAU & BTC), ubah fungsi *multi-stock scanner* menjadi **Multi-Timeframe Setup Scanner** (`15m`, `1H`, `4H`, `1D`) untuk mendeteksi ORB, *Bollinger/Keltner Squeeze*, dan *SMC CHoCH/BOS*. |
| **`trader-news`** | **SKIP / KEEP OURS** | Tetap pakai pipeline RSS Gold & Crypto (Kitco, FXStreet, CoinDesk, The Block, Cointelegraph) + FinBERT; hanya adopsi skema *event tagging* (`fomc`, `cpi`, `etf_flow`, `geopolitics`). |
| **`trader-broker`** | **ADAPT (Opsional)** | Pertahankan prinsip *paper trading by default* + konfirmasi eksplisit manusia (*plain-language order ticket*) sebelum eksekusi order apa pun. |
| **`trader-analyst` & `trader-congress`** | **SKIP** | Khusus laporan SEC EDGAR/XBRL & transaksi saham Kongres AS; tidak relevan untuk XAU/USD maupun BTC/USDT. |

---

## 3. Analisis Kekurangan Fundamental & Teknikal Saat Ini

### A. Kekurangan pada Layer Data & Fundamental

1. **Tidak Ada Feed Health & Cross-Price Sanity Check:** UI menampilkan `WS STREAM LIVE` meskipun harga meleset `$959` dari pasar asli. Sistem wajib membandingkan harga feed utama XAU/USD terhadap *sanity anchor* (mis. Yahoo Finance `GC=F` / `XAUUSD=X` atau `PAXG/USDT` di Binance) setiap 5 menit; jika deviasi $> 1.5\%$ atau data *stale* $> 2 \times \text{timeframe}$, paksa status **`DEGRADED / SIMULATED`** dan blokir seluruh sinyal entry.
2. **Data Fundamental XAU Belum Lengkap:**
   * **CME FedWatch Implied Rate Probabilities** (ekspektasi *rate cut/hike* pertemuan FOMC berikutnya) belum masuk ke panel makro.
   * **Gold/Silver Ratio (`XAU/XAG`) & US 2Y/10Y Yield Curve (`T10Y2Y`)** sangat berguna untuk membedakan reli emas berbasis *inflation hedge* vs *recession/flight-to-safety*.
3. **Data Fundamental & Derivatives BTC Belum Lengkap:**
   * **Spot vs. Perpetual Basis (Annualized Premium)** & **Coinbase Premium Index** (indikator permintaan institusional AS yang sering mendahului pergerakan harga).
   * **Liquidation Cluster Heatmap Proximity** (jarak harga saat ini ke klaster likuidasi besar di atas/bawah dari CoinGlass/exchange feeds) untuk menghindari *stop-hunt*.
4. **Kalender Ekonomi & News Belum Terverifikasi Live:** Headline berita wajib menyimpan `published_at_utc` asli dan `source_url` yang bisa diklik; kalender blackout harus mengambil data rilis aktual (bukan tanggal *mock* relatif dari `now()`).

### B. Kekurangan pada Layer Teknikal & Market Structure

1. **Belum Ada Modul Smart Money Concepts (SMC) — Sesuai Chart TradingView Kamu:** Di Image 2, kamu menganalisis XAUUSD 15m dengan **LuxAlgo SMC** (`BOS`, `CHoCH`, `EQH/EQL`, `Weak High / Strong Low`, dan *Order Block / Supply-Demand zones*). Menambahkan modul SMC deterministik akan memberi sinyal struktur harga (*price action*) yang jauh lebih presisi dibanding indikator lagging (EMA/MACD) semata.
2. **Noise Timeframe `15m` Tanpa Multi-Timeframe Synchronization:** Backtest XAU/USD dan BTC/USDT pada `15m` sangat rentan *whipsaw* jika `HTF` (`4H`/`1D`) dan `LTF` (`15m`) tidak di-resample dari sumber bar yang sama atau jika *stop-loss* ATR terlalu sempit ($< 1.5\times \text{ATR}$).
3. **Multi-Agent Synthesis Terkunci di Standby:** Saat $|S_{\text{total}}| < 35$, panel `Multi-Agent Bull vs. Bear Synthesis` kosong. Trader justru paling butuh penjelasan saat pasar *conflicted* (misal teknikal bullish tapi makro bearish) melalui tombol **Manual Trigger / On-Demand Synthesis**.

---

## 4. Mathematical Formulations & Programming Specifications (v2 Upgrade)

Instruksi implementasi presisi untuk **Gemini 4 Carbon**:

### 4.1 Feed Health & Cross-Source Price Sanity Gate (`src/core/feed_guard.py`)

Setiap tick/candle yang masuk wajib melewati validasi sebelum masuk ke `signal_scorer.py`:

$$
\text{IsStale} = (t_{\text{now}} - t_{\text{last\_bar}}) > 2 \cdot \Delta_{\text{TF}}
$$

$$
\text{PriceDeviation} = \frac{|P_{\text{primary}} - P_{\text{anchor}}|}{P_{\text{anchor}}}
$$

* **Hard Rule:** Jika `is_mock == True` **OR** `IsStale == True` **OR** `PriceDeviation > 0.015` (1.5%):
  * Set `feed_status = "SIMULATED_FALLBACK"` atau `"STALE_ERROR"` (warna merah/amber di UI, **dilarang** menampilkan `WS STREAM LIVE`).
  * Paksa `direction = "NEUTRAL"` dan `execution_allowed = False`.

### 4.2 Deterministic Smart Money Concepts Module (`src/quant/smc.py`)

Mengimplementasikan deteksi struktur pasar non-repainting (berbasis *confirmed swing pivot* dengan lookback kiri/kanan $L = 5$ bar):

1. **Confirmed Swing High / Low:**
   * Bar $i$ adalah *Swing High* jika $H_i = \max(H_{i-L}, \dots, H_{i+L})$ (dikonfirmasi pada bar $i+L$, nol *look-ahead bias*).
   * Bar $i$ adalah *Swing Low* jika $L_i = \min(L_{i-L}, \dots, L_{i+L})$.
2. **BOS (Break of Structure) & CHoCH (Change of Character):**
   * Jika tren struktur saat ini *Bullish* dan candle **close** di bawah *last protected Swing Low* ($C_t < \text{SL}_{\text{last}}$) → emit **`BEARISH_CHOCH`** (seperti yang terjadi di Image 2 TradingView XAUUSD di area \~\$3,645!).
   * Jika tren struktur saat ini *Bearish* dan candle **close** di bawah *Swing Low* baru → emit **`BEARISH_BOS`**. (Simetris untuk *Bullish*).
3. **Equal Highs / Equal Lows (`EQH` / `EQL`) Liquidity Pool:** Dua *swing pivot* berturut-turut dianggap `EQH`/`EQL` jika:

   $$
   |P_{\text{swing}, k} - P_{\text{swing}, k-1}| \le 0.15 \cdot \text{ATR}_{14}
   $$
4. **SMC Structure Score ($S_{\text{smc}} \in [-1.0, +1.0]$):**
   * `+1.0`: `BULLISH_BOS` + harga *retest* di dalam *Bullish Order Block* / *Strong Low* tanpa menembus bawah.
   * `+0.5`: `BULLISH_CHOCH` terkonfirmasi *close*.
   * `-0.5`: `BEARISH_CHOCH` terkonfirmasi *close*.
   * `-1.0`: `BEARISH_BOS` + penolakan dari *Bearish Order Block* / *Supply Zone*.

### 4.3 Time Machine: 10,000x Empirical Monte Carlo Pre-Trade Simulator (`src/quant/timemachine.py`)

Diadaptasi dari `trader-timemachine` di [jakeschincariol/day-trader-skill](https://github.com/jakeschincariol/day-trader-skill) untuk XAU/USD dan BTC/USDT (mendukung **Long & Short**):

1. Ambil 60 hari terakhir data historis riil pada timeframe eksekusi (`5m` atau `15m`) untuk aset target, kelompokkan *log-return* per bar berdasarkan *time-of-day bucket* (penting untuk menangkap lonjakan volatilitas London/NY Open pada XAU).
2. Given kandidat trade $(P_{\text{entry}}, P_{\text{SL}}, P_{\text{TP1}}, \text{side} \in \{+1, -1\})$ dan horizon $K$ bar (misal $K = 32$ bar untuk 8 jam pada `15m`):
   * Gunakan `rng = np.random.default_rng(seed)` (deterministik berdasarkan `date + asset + bar_ts`).
   * Jalankan $N = 10{,}000$ simulasi jalur (*block-bootstrap* dengan panjang blok $b = 4$ bar agar autokorelasi volatilitas/clustering tetap terjaga):

     $$
     P^{(m)}_{j} = P^{(m)}_{j-1} \cdot \exp(r^{(m)}_{j}), \quad j = 1, \dots, K
     $$
   * Cek pada setiap jalur $m$ apakah `TP1` atau `SL` tersentuh lebih dulu (menggunakan *high/low ratio* relatif dari bar sampel).
3. **Output Metrik Wajib:**

   $$
   P_{\text{TP}} = \frac{\#\{\text{hit TP1 first}\}}{N}, \quad P_{\text{SL}} = \frac{\#\{\text{hit SL first}\}}{N}, \quad P_{\text{open}} = 1 - P_{\text{TP}} - P_{\text{SL}}
   $$

   $$
   E[R] = \frac{1}{N} \sum_{m=1}^{N} \frac{\text{side} \cdot (P_{\text{exit}}^{(m)} - P_{\text{entry}})}{|P_{\text{entry}} - P_{\text{SL}}|}
   $$
4. **Time Machine Gate:** Jika $E[R] \le 0.05$ atau $P_{\text{SL}} > 0.55$, turunkan status sinyal menjadi `STANDBY (LOW_EMPIRICAL_EDGE)` dan tampilkan peringatan *"Coin-Flip / Negative Expectancy"*.

### 4.4 Completed-Bar Entry State Machine & Hard Pre-Trade Risk Firewall (`src/risk/firewall.py`)

Diadaptasi dari `trader-entry` dan `trader-risk`:

* **Entry State Machine:** `NOT_OPEN` → `WAITING_CLOSE` → `TRIGGERED` (hanya saat `bar.is_closed == True`) → `EXPIRED` (jika validitas setup lewat $> 4$ bar) / `BLACKOUT`.
* **Hard Risk Firewall Checks (semua wajib `PASS` sebelum status `EXECUTABLE`):**
  1. `feed_health == "LIVE_VERIFIED"`
  2. `blackout_active == False`
  3. `daily_realized_pnl_pct > -2.0%` (*Daily Loss Limit*)
  4. `trades_today_for_asset < 3` (*Max Trades/Day*)
  5. `minutes_since_last_stopout >= 60` (*Tilt / Loss Cooldown*)
  6. `risk_reward_ratio >= 2.0`
  7. `timemachine_expected_r > 0.05`

### 4.5 Diagnostic Factor Ablation & Backtest Repair (`src/backtest/diagnostics.py`)

Untuk memperbaiki **Sharpe `-5.26 / -9.14`** dan **RankIC `-0.098`** yang terlihat di Image 1:

1. **Per-Factor RankIC Audit:** Hitung Spearman Rank Correlation untuk masing-masing faktor $k \in \{\text{trend}, \text{smc}, \text{fund}, \text{flow}, \text{mom}, \text{kronos}, \text{news}\}$ terhadap *forward return* $r_{t \to t+H}$ ($H \in \{4, 12, 24\}$ bar) pada data **historis riil** (bukan data sintetis!):

   $$
   \text{RankIC}_k(H) = \text{Spearman}\big(S_{k, t},\; \ln(C_{t+H} / C_t)\big)
   $$
   * Jika $\text{RankIC}_k < -0.02$ secara konsisten, audit kode faktor tersebut untuk mencari *sign inversion* atau ganti perannya menjadi filter *mean-reversion*.
2. **Minimum Trade Sample & Realistic Cost Model:**
   * Terapkan spread & komisi realistis (`XAU/USD`: 2.5 bps round-trip; `BTC/USDT`: 6–10 bps round-trip).
   * Jangan menampilkan Sharpe/Sortino jika `total_trades < 30` (tampilkan label `INSUFFICIENT_SAMPLE (N < 30)` alih-alih angka ekstrem `-20.00`).
3. **Updated Composite Score Weights (Menambahkan SMC 15%):**
   * **XAU/USD:** Trend (`0.20`), SMC Structure (`0.15`), Macro/COT (`0.22`), VWAP/Order Flow (`0.15`), Momentum/Squeeze (`0.10`), Kronos (`0.08`), FinBERT News (`0.10`).
   * **BTC/USDT:** Trend (`0.18`), SMC Structure (`0.15`), On-Chain/ETF (`0.20`), CVD/OI/Funding (`0.20`), Momentum/Squeeze (`0.10`), Kronos (`0.10`), FinBERT News (`0.07`).

### 4.6 Updated Pydantic v2 Contracts (`src/core/schemas.py` Additions)

```python
from enum import Enum
from typing import List, Optional
from pydantic import BaseModel, Field

class FeedHealthStatus(str, Enum):
    LIVE_VERIFIED = "LIVE_VERIFIED"
    DELAYED_FEED = "DELAYED_FEED"
    SIMULATED_FALLBACK = "SIMULATED_FALLBACK"
    STALE_ERROR = "STALE_ERROR"

class EntryState(str, Enum):
    WAITING_CLOSE = "WAITING_CLOSE"
    TRIGGERED = "TRIGGERED"
    EXPIRED = "EXPIRED"
    BLACKOUT = "BLACKOUT"

class SMCStructure(BaseModel):
    bias: str  # "BULLISH" | "BEARISH" | "RANGING"
    last_event: Optional[str] = None  # "BULLISH_BOS", "BEARISH_CHOCH", etc.
    weak_high: Optional[float] = None
    strong_low: Optional[float] = None
    nearest_ob_zone: Optional[tuple[float, float]] = None
    smc_score: float = Field(..., ge=-1.0, le=1.0)

class TimeMachineOdds(BaseModel):
    iterations: int = 10000
    seed: int
    horizon_bars: int
    prob_tp1_first: float = Field(..., ge=0.0, le=1.0)
    prob_sl_first: float = Field(..., ge=0.0, le=1.0)
    prob_still_open: float = Field(..., ge=0.0, le=1.0)
    expected_r: float
    verdict: str  # "POSITIVE_EDGE" | "COIN_FLIP" | "NEGATIVE_EDGE"

class RiskFirewallResult(BaseModel):
    passed: bool
    failed_rules: List[str] = []
    daily_pnl_pct: float
    trades_today: int
    cooldown_remaining_min: int = 0
```

---

## 5. Phased Fix & Upgrade Roadmap (Untuk Gemini 4 Carbon)

### Sprint 1 — P0 Live Feed Repair & Truthful Status Telemetry (Prioritas Tertinggi)

1. Audit `src/ingestion/xau_stream.py` dan `btc_stream.py`: hapus atau isolasi *mock fallback* agar tidak pernah menyamar sebagai `WS STREAM LIVE`.
2. Hubungkan live feed nyata: **Twelve Data WebSocket / MetaTrader 5 / OANDA** untuk `XAU/USD` (verifikasi harga cocok dalam $\pm 0.5\%$ dengan TradingView `$3,600+`) dan **Binance/Bybit WebSocket (`cryptofeed` / `ccxt`)** untuk `BTC/USDT`.
3. Implementasikan `src/core/feed_guard.py` dan ubah badge UI menjadi 4 state warna (`LIVE_VERIFIED`, `DELAYED`, `SIMULATED`, `STALE`).
4. Pastikan semua timeframe (`15m`, `1H`, `4H`, `1D`, `1W`) di-resample dari satu sumber OHLCV kanonis agar `HTF EMA Bias` selalu konsisten dengan chart.
5. **Acceptance Test:** Harga `XAU/USD` di UI cocok dengan TradingView; ketika koneksi API diputus, badge langsung berubah merah (`SIMULATED_FALLBACK` / `STALE_ERROR`) dan sinyal terkunci di `NEUTRAL`.

### Sprint 2 — Live News, Real Economic Calendar & Backtest Root-Cause Fix

1. Ganti *hardcoded mock headlines* dengan RSS parser nyata (Kitco, FXStreet, CoinDesk, The Block, Cointelegraph) yang menyimpan `published_at_utc` + clickable `source_url`, lalu jalankan FinBERT pada teks aktual.
2. Ganti tabel kalender blackout *hardcoded* dengan feed kalender ekonomi riil (ForexFactory / Investing / OpenBB) yang menampilkan tanggal FOMC, CPI, PCE, dan NFP aktual.
3. Jalankan `src/backtest/diagnostics.py` (ablation RankIC per faktor) pada **data historis riil 1–2 tahun** (bukan data sintetis). Perbaiki *sign inversion* pada faktor yang memiliki $\text{RankIC} < 0$, tampilkan jumlah trade `N`, dan hapus *clamp* `-20.00` pada Sortino saat `N < 30`.
4. **Acceptance Test:** Backtest historis riil XAU/USD dan BTC/USDT pada `1H`/`4H` menampilkan `RankIC > 0`, `Profit Factor > 1.1`, dan `Win Rate` realistis (tidak `0.0%`).

### Sprint 3 — Integrasi `day-trader-skill` (Time Machine, State Machine, Risk Firewall) & SMC

1. Implementasikan `src/quant/smc.py` (deteksi non-repainting `BOS`, `CHoCH`, `EQH/EQL`, `Weak High / Strong Low`, dan *Order Block*) serta tampilkan overlay-nya pada K-Line chart UI.
2. Implementasikan `src/quant/timemachine.py` (10.000x *block-bootstrap* Monte Carlo simulator dengan *deterministic seed*) dan tambahkan widget **"Time Machine Pre-Trade Odds"** di sebelah panel ATR Risk.
3. Implementasikan `src/risk/firewall.py` (*Daily Loss Limit*, *Max Trades/Day*, *Loss Cooldown*, *Completed-Bar Entry State Machine*, dan *London/NY ORB*).
4. Tambahkan tombol **"Run Deep Analysis Now"** pada panel `Multi-Agent Bull vs. Bear Synthesis` agar tetap bisa dijalankan saat pasar `NEUTRAL`.
5. **Acceptance Test:** Buat *offline deterministic test suite* (`tests/fixtures/`) berisi potongan 60 hari data riil `5m`/`15m` XAU/USD dan BTC/USDT; seluruh test SMC, Time Machine, Firewall, dan anti-*look-ahead* lulus 100%.

### Sprint 4 — Fundamental Expansion & 14-Day Paper Forward Validation

1. Tambahkan metrik fundamental tambahan: **CME FedWatch probabilities**, **Gold/Silver Ratio (`XAU/XAG`)**, **BTC Coinbase Premium**, dan **Perpetual Annualized Basis**.
2. Jalankan sistem dalam mode *paper signal logging* selama 14 hari penuh, catat setiap sinyal ke TimescaleDB beserta probabilitas `TimeMachineOdds`, lalu bandingkan akurasi prediksi vs realisasi (*calibration check*) sebelum mempertimbangkan eksekusi otomatis.
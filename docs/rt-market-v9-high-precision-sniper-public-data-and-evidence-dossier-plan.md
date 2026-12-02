# PRD & Quant Research Blueprint v9: V8 Backtest Integrity Audit, High-Precision A+ Sniper Mode, Free Institutional Data Collectors & Zero-Black-Box Trade Evidence Dossier (`rt-market`)

**Document Version:** 9.0\
**Target Repository:** `https://github.com/xDzaky/rt-market` (Berangkat dari V8 Institutional commit `48acbe1`)\
**Target Coding Agent:** **Gemini 4 Carbon**\
**Objectives:**

1. Melakukan **audit integritas angka V8** (memastikan `+3,372%` BTC 2Y & `+1,459%` XAU 6Y bebas dari *hybrid interpolation bias* dan *intrabar fill optimism*, serta memperbaiki **G5 `MC95_DD 25.6%`** pada BTC 6Y agar lulus `6/6`).
2. Menjawab target **Win Rate tinggi & SL minimal** secara jujur dan matematis melalui **A+ Ultra-Selective Sniper Mode** (`Non-SL Rate 75%–85%` tanpa *negative-skew blowup*).
3. Memperluas *knowledge* dan data pasar menggunakan **Free & Compliant Public Institutional Data Collectors** (Binance Top-Trader/Taker Ratio, Deribit Options IV/Put-Call, Mempool On-Chain, Dukascopy, FRED, CFTC COT) tanpa melanggar *paywall*.
4. Mewajibkan **Trade Evidence Dossier** (data bukti lengkap pada setiap `OPEN`, `TP`, `BEP`, dan `SL`) yang terhubung langsung ke **Closed-Loop SL Autopsy & Meta-Labeling** agar tidak ada sinyal "asal buy/sell".

---

## 1. Audit Integritas V8 (WAJIB Dicek Sebelum Memakai Uang Riil!)

Peningkatan V8 pada **XAU/USD 2025–2026 Real 1H** (`+15.63% → +39.10%`, `PF 1.48`, `SL turun -22.1%`, `6/6 CERTIFIED_FOR_LIVE`) adalah progres yang sangat solid. Namun, sebagai praktisi kuantitatif, ada **3 anomali pada tabel V8 yang WAJIB diaudit** sebelum menyentuh modal riil Rp10 juta:

| Anomali pada Laporan V8 | Mengapa Perlu Diaudit Segera? | Tes Verifikasi Wajib di `tests/test_v8_integrity.py` |
| :--- | :--- | :--- |
| **1. Gap Ekstrem: XAU 2Y Real 1H (`+39.1%`) vs XAU 6Y (`+1,459.3%`)** | Jika data `2020–2024` masih memakai *hybrid daily-to-hourly interpolation* (`real_historical_hybrid_1d_1h`), bar 1H hasil interpolasi dari 1D terlalu mulus (*artificially smooth trends*) sehingga SMC/SuperTrend terlihat jauh lebih mudah ditebak daripada 1H riil. | Pastikan 100% bar `2020–2026` diunduh dari **real 1H candles** ([dukascopy-go](https://github.com/Nosvemos/dukascopy-go) untuk XAU/USD; [Binance Vision](https://github.com/ZhaorongDai/binance-data-downloader) untuk BTC/USDT) — **nol interpolasi dari 1D!** |
| **2. BTC 2Y (`+3,372%`, `Sharpe 5.66`, `667 trades`)** | `Sharpe 5.66` pada strategi directional 1H sangat jarang terjadi di pasar riil tanpa *intrabar fill optimism* (mis. 1 candle 1H menyentuh `TP1/TP2` + `SL` sekaligus, atau `Pyramid` terisi dan langsung profit pada bar yang sama). | Terapkan **Strict Sub-Bar (`1m`) / Worst-Case Intrabar Fill**: jika `High >= TP` dan `Low <= SL` di candle 1H yang sama, **wajib anggap SL kena duluan**; dan *pyramid add-on* hanya boleh aktif mulai **bar berikutnya (`t+1`)**. |
| **3. BTC 6Y Gagal Gate 5 (`MC95_DD 25.6%`)** | Di rezim *crypto winter* 2022, volatilitas dan *losing streak* BTC jauh lebih panjang daripada 2025–2026, sehingga *Monte Carlo 95th DD* tembus `25.6%`. | Aktifkan **Bear-Regime Volatility Throttle** (`risk = 0.5%` saat `1D Close < EMA 200` atau saat `DD > 5%`) untuk menekan `MC95_DD` BTC 6Y ke **`< 18%`** agar lulus penuh **`6/6 CERTIFIED_FOR_LIVE`**. |

---

## 2. Realitas Matematis: Target "Win Rate 80–90% & SL < 10%" vs. A+ Sniper Mode

Sebagai praktisi pasar puluhan tahun, penting untuk meluruskan satu hal krusial:

* **Win Rate `67.92%` dengan `PF 2.21` dan `E[R] +0.460R` pada BTC V8 sebenarnya sudah luar biasa tinggi** untuk sistem *directional* (bahkan *quant fund* institusional umumnya bekerja di Win Rate `52%–62%`).
* **Mengapa memaksa `Win Rate 90%` & `SL < 10%` bisa berbahaya?** Secara matematis, satu-satunya cara mencapai `SL < 10%` di pasar volatil seperti BTC/XAU tanpa menyaring 90% peluang adalah dengan **memperlebar SL menjadi `5×–8× ATR` dan mengambil TP kecil (`0.3R`)**. Strategi seperti ini disebut *negative skew* (*picking up pennies in front of a steamroller*): menang 9 kali kecil, lalu 1 kali *flash crash* menghapus seluruh profit setahun!

### Solusi Kuantitatif yang Sehat: **`A+ High-Precision Sniper Mode`** (`Non-SL Rate 75%–85%`)

Jika kamu mengutamakan **SL sekecil mungkin dan konsistensi kemenangan sangat tinggi** (meski jumlah trade lebih sedikit dan lebih selektif), implementasikan mode **`SNIPER_A_PLUS`** sebagai opsi terpisah di samping mode **`BALANCED_V8`**:

1. **Ultra-Selective Confluence Gate (Hanya Ambil Top 15–20% Setup Terbaik):**
   * Wajib memenuhi **minimal 5 dari 6 pilar institusional**:
     1. `MTF 1D + 4H` searah 100% (nol *counter-trend*).
     2. Harga berada tepat di **POI Institusional** (`Order Block` / `FVG` / `VPVR VAL-VAH-POC` / `Discount/Premium OTE`).
     3. Terjadi **Liquidity Sweep (`BSL`/`SSL`/`IDM`) + VSA Absorption** (`Stopping Volume` / `No Supply` / `No Demand`).
     4. **Order Flow & Positioning Confirm:** Untuk BTC → `Top-Trader Long/Short Position Ratio` searah + `Taker Buy/Sell Ratio > 1.05` (Long) / `< 0.95` (Short) + `Funding` tidak *crowded*. Untuk XAU → `DXY` & `10Y Real Yield (DFII10)` tidak melawan arah.
     5. **Candlestick Confirmation** (`Pin Bar` / `Engulfing` / `Displacement`) pada *closed bar*.
     6. **Meta-Labeler Win Probability:** $p_{\text{win}} \ge 0.70$ (dilatih via *Purged K-Fold Walk-Forward*).
2. **Early Partial Lock + True BEP Structure (Mengubah Calon SL Menjadi BEP/Profit Kecil):**
   * `TP1 @ +0.90R`: Tutup **`45%`** posisi + segera geser SL sisa `55%` ke **True BEP** (`net_pnl >= 0` setelah fee/spread).
   * `TP2 @ +2.20R`: Tutup **`35%`** posisi + geser SL sisa `20%` ke `+1.0R`.
   * `TP3 Runner (20%)`: *Chandelier Exit* (`3.0 × ATR`).
   * **Ekspektasi Realistis & Aman:** Mendorong **Non-SL Rate (Win + BEP)** ke **`75%–85%`** dan menekan **Full SL Rate** ke **`15%–25%`** dengan tetap menjaga **Positive Expectancy** dan **SL struktural ketat** (bebas risiko *blowup*).

---

## 3. Free & Compliant Institutional Data Acquisition Matrix (Public APIs & Open Collectors)

Untuk memperkaya data analisis XAU/USD dan BTC/USDT secara efisien **tanpa biaya mahal dan tanpa melanggar *paywall* atau ToS**, tambahkan 4 kolektor data publik gratis berikut (`src/ingestion/public_collectors/`):

### 3.1 BTC/USDT — Free Institutional Derivatives, Options & On-Chain Endpoints (No API Key!)

| Sumber Data & Referensi | Endpoint Publik / Pustaka | Metrik Institusional yang Diambil | Cara Pakai di Engine Sinyal |
| :--- | :--- | :--- | :--- |
| **Binance USDS-M Futures Public API** ([Docs](https://developers.binance.com/en/docs/catalog/core-trading-derivatives-trading-usd-s-m-futures/api/rest-api/market-data), [Python SDK](https://github.com/binance/binance-futures-connector-python/blob/main/binance/um_futures/market.py)) | `GET /futures/data/topLongShortPositionRatio` <br> `GET /futures/data/globalLongShortAccountRatio` <br> `GET /futures/data/takerlongshortRatio` <br> `GET /futures/data/openInterestHist` | **Top-Trader Positioning** (Smart Money), **Retail Positioning** (Global Accounts), **Taker Buy/Sell Volume Ratio** (CVD natif), dan **Open Interest**. | **Smart Money vs. Retail Divergence:** Jika `Top Traders` dominan Long sementara `Global Retail` dominan Short + `Taker Ratio > 1.05` → skor konfluensi Long `+15 poin`! |
| **Deribit Public Options API** ([Collector Repo](https://github.com/schepal/deribit_data_collector/blob/master/deribit_data.py), [Terifi](https://github.com/coinmetrics/terifi)) | `GET https://www.deribit.com/api/v2/public/get_book_summary_by_currency?currency=BTC&kind=option` | **Implied Volatility (IV/DVOL)**, **Put/Call Open Interest Ratio**, dan **Options Max Pain / High-OI Strike Walls**. | Jika `IV` sedang sangat tinggi (pasar panik) → perlebar SL berbasis IV & kurangi ukuran posisi; Strike dengan OI terbesar bertindak sebagai **magnet / resistance likuiditas** untuk target `TP2/TP3`. |
| **Mempool.space Public API** ([REST Docs](https://mempool.space/docs/api/rest)) | `GET https://mempool.space/api/v1/fees/recommended` <br> `GET https://mempool.space/api/v1/difficulty-adjustment` | **On-Chain Fee Pressure (`sat/vB`)**, kepadatan mempool, dan tren *difficulty adjustment* (kesehatan miner). | Lonjakan *on-chain fee* mendadak sering menyertai volatilitas ekstrem / pergerakan *whale* ke bursa (filter risiko tambahan). |

### 3.2 XAU/USD — Free Macro, Positioning, Intermarket & Calendar Collectors

| Sumber Data & Referensi | Endpoint Publik / Pustaka | Metrik Institusional yang Diambil | Cara Pakai di Engine Sinyal |
| :--- | :--- | :--- | :--- |
| **Dukascopy Public Feed** ([dukascopy-go](https://github.com/Nosvemos/dukascopy-go)) | `pip install "dukascopy-go[pandas]"` | Real tick & 1m/15m/1H OHLCV **XAU/USD + XAG/USD (Silver) + DXY proxy** lengkap dengan **bid/ask spread asli**. | Menghilangkan 100% ketergantungan pada data *hybrid* untuk backtest 2020–2026 + menghitung **Gold/Silver Ratio (`XAU/XAG`)** dan **SMT Divergence vs DXY**. |
| **FRED / ALFRED Point-in-Time** ([mortada/fredapi](https://github.com/mortada/fredapi)) | `DFII10`, `DTWEXBGS`, `T10Y2Y`, `FEDFUNDS`, `WALCL`, `RRPONTSYD`, `WTREGEN` | **10Y Real Yield**, Broad USD, Yield Curve, dan **US Net Liquidity** secara *point-in-time* (bebas bias revisi). | Menentukan **Macro Bias Multiplier** (`0.5×` s.d. `1.25×`) dan memblokir *counter-macro breakout*. |
| **CFTC COT Weekly Archives** ([Mcamin/cftc-cot](https://github.com/Mcamin/cftc-cot)) | `cot_download_year(..., "disaggregated_fut")` | Net Positioning *Managed Money* vs *Producer/Merchant* pada **COMEX Gold** & **CME Bitcoin**. | Mendeteksi *crowded institutional positioning* (`> 90th percentile` = waspada *reversal*). |
| **Public RSS & Calendar Feeds** | Kitco, FXStreet, CoinDesk, The Block, Cointelegraph + ForexFactory weekly JSON | Berita real-time tersaring regex domain + jadwal rilis *High-Impact* USD (FOMC, CPI, PCE, NFP). | *FinBERT sentiment* bersih + *Hard Event Blackout Gate* (`-30m / +15m`). |

---

## 4. Zero-Black-Box Trade Evidence Dossier & Closed-Loop SL Learning (`src/analytics/evidence_dossier.py`)

Untuk memastikan **tidak ada satu pun sinyal yang bersifat "asal BUY/SELL"**, setiap kali sistem membuka posisi, mengenai TP/BEP, atau terkena SL, engine **wajib menulis objek `TradeEvidenceDossier`** ke database & menampilkannya di UI saat baris trade diklik:

### 4.1 Skema Pydantic v2 (`TradeEvidenceDossier`)

```python
from datetime import datetime
from typing import Dict, List, Literal, Optional
from pydantic import BaseModel, Field

class EntryEvidence(BaseModel):
    mtf_alignment: Dict[str, str]          # {"1D": "BULL", "4H": "BULL", "1H": "PULLBACK"}
    smc_poi_triggered: List[str]           # ["BULLISH_OB_4H", "SSL_SWEEP", "FVG_RETEST"]
    volume_vsa_signals: List[str]          # ["VPVR_VAL_BOUNCE", "VSA_STOPPING_VOLUME", "CVD_POS"]
    candlestick_trigger: str               # "PIN_BAR_AT_OB" | "ENGULFING_VOL"
    intermarket_macro: Dict[str, float]    # {"dfii10_slope": -0.08, "dxy_slope": -0.45, "xau_xag_roc": -0.6}
    derivatives_options: Dict[str, float]  # {"top_ls_ratio": 1.42, "taker_ratio": 1.18, "btc_dvol": 54.2, "pcr": 0.62}
    news_sentiment_score: float
    meta_label_prob_win: float = Field(..., ge=0.0, le=1.0)
    sl_rationale: str                      # "Below SSL sweep wick 3588.20 + 0.35*ATR buffer"
    tp_rationale: Dict[str, str]           # {"TP1": "Session VWAP 3620", "TP2": "VAH / PDH 3655", "TP3": "Runner"}

class PostTradeAutopsy(BaseModel):
    exit_reason: Literal["SL", "BEP", "TP1_TP2", "TP3_RUNNER", "TIME_STOP"]
    realized_r: float
    mae_r: float
    mfe_r: float
    post_sl_mfe_12bars_r: float            # Deteksi apakah SL sekadar wick stop-hunt
    failure_bucket: Literal[
        "WIN_OR_BEP",
        "SL_WICK_STOPHUNT",
        "SL_PROFIT_GIVEBACK",
        "SL_ADVERSE_REGIME",
        "SL_CROWDED_DERIVATIVES",
        "SL_SPREAD_OR_NEWS",
    ]
    root_cause_summary: str                # Penjelasan otomatis berbasis data (bukan tebakan)
    recommended_filter_action: str         # Mis. "Block entry when funding_z > 1.8 & taker_ratio < 0.95"

class TradeEvidenceDossier(BaseModel):
    trade_id: int
    asset: Literal["XAU/USD", "BTC/USDT"]
    strategy_mode: Literal["BALANCED_V8", "SNIPER_A_PLUS"]
    opened_at_utc: datetime
    closed_at_utc: Optional[datetime] = None
    side: Literal["LONG", "SHORT"]
    entry_evidence: EntryEvidence
    autopsy: Optional[PostTradeAutopsy] = None
```

### 4.2 Closed-Loop SL Reduction Pipeline (Dari Data SL Menjadi Filter & Profit Baru)

1. **Tahap 1 — Automated SL Clustering (Mingguan/Bulanan):** Kelompokkan seluruh `TradeEvidenceDossier` yang berstatus `exit_reason == "SL"` berdasarkan kombinasi fitur (`failure_bucket`, `session_utc`, `adx_bucket`, `funding_z_bucket`, `premium_discount_zone`).
2. **Tahap 2 — Statistical Feature Blame Attribution (SHAP / Lift Ratio):** Hitung *SL Lift Ratio* untuk setiap kondisi fitur $f$:

   $$
   \text{SL\_Lift}(f) = \frac{P(\text{SL} \mid f)}{P(\text{SL}_{\text{baseline}})}
   $$

   Jika suatu kondisi memiliki $\text{SL\_Lift}(f) \ge 1.6$ pada minimal `N >= 15` trade historis (contoh: *"Entry Long BTC saat `top_ls_ratio < 0.9` dan `Premium > 75%` menghasilkan SL 1.9× lebih sering"*), sistem menandainya sebagai **High-Risk Toxic Signature**.
3. **Tahap 3 — Walk-Forward Validation Sebelum Aktivasi Filter:** Setiap kandidat *Toxic Signature* atau pembaruan **Meta-Labeler** wajib diuji pada jendela *Out-of-Sample* berikutnya; filter hanya dipromosikan ke *live* jika terbukti **menurunkan SL Rate** sekaligus **menaikkan OOS Profit Factor & Sharpe** (menghindari *overfitting*).

---

## 5. Phased Implementation Roadmap (Untuk Gemini 4 Carbon)

### Sprint 1 — Audit Integritas V8 & Perbaikan BTC 6Y Gate 5 (Hari 1–2)

1. Buat `tests/test_v8_integrity.py` untuk mengaudit 3 hal: (a) verifikasi 100% data `2020–2026` adalah **real 1H candles** (nol interpolasi dari 1D), (b) verifikasi **worst-case intrabar SL-first fill** & *no same-bar pyramid TP*, dan (c) jalankan ulang backtest V8 di atas data 1H murni untuk mendapatkan *baseline* sejujurnya.
2. Tambahkan **Bear-Regime Volatility Throttle** pada BTC (`risk = 0.5%` saat `1D < EMA200` atau `DD > 5%`) agar `BTC 2020–2026 (6Y)` menurunkan `MC95_DD` dari `25.6%` menjadi `< 18%` dan lulus penuh **`6/6 CERTIFIED_FOR_LIVE`**.

### Sprint 2 — Free Public Institutional Data Collectors (Hari 3–5)

1. Implementasikan `src/ingestion/public_collectors/binance_positioning.py` (`topLongShortPositionRatio`, `globalLongShortAccountRatio`, `takerlongshortRatio`, `openInterestHist`).
2. Implementasikan `src/ingestion/public_collectors/deribit_options.py` (BTC `IV/DVOL`, `Put/Call Ratio`, `Max Pain / OI Strike Walls`) dan `mempool_onchain.py` (fee rate & difficulty).
3. Integrasikan `XAU/XAG` (Gold/Silver Ratio) dan `DXY` *SMT Divergence* dari feed publik Dukascopy/FRED.

### Sprint 3 — `SNIPER_A_PLUS` High-Precision Mode & `TradeEvidenceDossier` (Hari 6–9)

1. Implementasikan `SNIPER_A_PLUS` mode (5-of-6 institutional confluence + Meta-Labeler $p_{\text{win}} \ge 0.70$ + `TP1 45% @ +0.90R + True BEP`) di samping mode `BALANCED_V8`, lengkap dengan *toggle* pemilih mode di UI.
2. Implementasikan `src/analytics/evidence_dossier.py` dan *SL Lift Ratio* analyzer (`src/analytics/sl_lift_analyzer.py`) sehingga setiap baris pada *Trade Ledger* dapat diklik untuk membuka **Drawer / Modal "Trade Evidence & SL Autopsy"** yang menampilkan alasan data lengkap di balik setiap *Open*, *SL*, *BEP*, dan *TP*.
3. **Acceptance Criteria:**
   * Nol trade tanpa `TradeEvidenceDossier` lengkap.
   * Mode `SNIPER_A_PLUS` pada data 1H riil (2020–2026) mencatat **Non-SL Rate (Win + BEP) `>= 75%`**, **Full SL Rate `<= 25%`**, dan lulus penuh **`6/6 CERTIFIED_FOR_LIVE`** untuk **XAU/USD maupun BTC/USDT** sebelum memasuki *14-Day Live Paper Parity Test*.
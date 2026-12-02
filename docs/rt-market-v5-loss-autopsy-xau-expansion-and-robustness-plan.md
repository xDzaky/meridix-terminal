# PRD & Quant Research Blueprint v5: Automated Stop-Loss Autopsy (Meta-Labeling), Multi-Regime XAU/USD Profit Expansion & 6–12 Month Real-Money Durability

**Document Version:** 5.0\
**Target Repository:** `https://github.com/xDzaky/rt-market` (Referensi commit terbaru: `6bd300d3b208a310171384eaebddf198cd31e5c3`)\
**Target Coding Agent:** **Gemini 4 Carbon**\
**Objectives:**

1. Membangun **Post-Mortem Stop-Loss Autopsy Engine (`MAE/MFE` + Failure Taxonomy)** dan **Meta-Labeling Secondary ML Layer** agar setiap *Stop-Loss* dianalisis secara matematis, tidak diulangi pada rezim yang sama, dan diubah menjadi *filter* atau peluang sinyal baru.
2. Membedah penyebab mengapa **jumlah trade & profit XAU/USD masih sangat kecil**, lalu memperluas strategi menjadi **4-Regime Gold Playbook (`XAUAlphaV3`)** dengan intermarket confirmation (`DXY`, `DFII10` Real Yield, `SMT Divergence`, & `4H Swing`) agar frekuensi dan rasio profit meningkat signifikan.
3. Membangun **6-Gate Real-Money Certification & Live Drift Watchdog** agar hasil *backtest* benar-benar realistis dan performa uang riil tetap tangguh saat dijalankan **6 hingga 12 bulan ke depan**.

*(Catatan Transparansi: Akses pembacaan langsung ke URL diff commit `6bd300d3` masih dibatasi oleh kebijakan sistem di sesi ini. Jika kamu ingin audit baris kode spesifik atau evaluasi CSV log trade hasil backtest commit tersebut, kamu bisa menempelkan potongan diff atau log trade-nya di chat.)*

---

## 1. Automated Stop-Loss Autopsy Engine: Mengubah Loss Menjadi Knowledge & Peluang Baru

Dalam sistem trading profesional, **Stop-Loss (SL) tidak boleh dibiarkan berlalu tanpa diagnosa**, tetapi juga **TIDAK BOLEH memicu perubahan aturan secara impulsif per 1 trade** (karena itu menyebabkan *overfitting* fatal). Solusi kuantitatif yang teruji adalah menggabungkan **MAE/MFE Excursion Autopsy** ([MAE/MFE Python Guide](https://sifting.io/blog/mae-mfe-python-trade-journal-historical-data); [MAE Stop-Loss Optimization](https://www.clearedge.trading/post/automated-futures-stop-loss-mae-analysis)) dengan **Meta-Labeling** dari Marcos López de Prado ([Meta-Labeling Strategies](https://quantstrategy.io/blog/meta-labeling-strategies-reducing-false-positives-in/); [Hudson & Thames](https://hudsonthames.org/does-meta-labeling-add-to-signal-efficacy-triple-barrier-method/)).

### 1.1 Metrik Wajib yang Direkam pada Setiap Trade (Khususnya SL)

Setiap kali trade ditutup, `src/analytics/loss_autopsy.py` menghitung 4 metrik ekskursi harga dari data bar riil:

1. **MAE (Maximum Adverse Excursion dalam satuan $R$):** Drawdown intra-trade terdalam melawan posisi sebelum tutup.

   $$
   \text{MAE}_R = \frac{\text{side} \cdot (P_{\text{entry}} - P_{\text{worst\_during}})}{|P_{\text{entry}} - P_{\text{SL}}|}
   $$
2. **MFE (Maximum Favorable Excursion dalam satuan $R$):** Profit mengambang tertinggi selama posisi terbuka.

   $$
   \text{MFE}_R = \frac{\text{side} \cdot (P_{\text{best\_during}} - P_{\text{entry}})}{|P_{\text{entry}} - P_{\text{SL}}|}
   $$
3. **Post-SL Counterfactual MFE ($\text{MFE}_{\text{post}, 12}$):** Pergerakan harga searah posisi asli dalam **12 bar setelah SL tersentuh** — untuk mendeteksi apakah kita hanya menjadi korban *stop-hunt / wick sweep*!
4. **Entry Context Vector ($\mathbf{x}_{\text{entry}}$):** Menyimpan *snapshot* lengkap saat entry (`regime`, `session_utc`, `adx_14`, `ker_20`, `vwap_dist_atr`, `atr_percentile`, `spread_to_atr`, `dfii10_slope`, `dxy_slope`, `smt_divergence`, `funding_z`, `cvd_slope`, `dist_to_opposing_ob`).

### 1.2 Taksonomi 4 Akar Masalah Stop-Loss & Konversi Menjadi Peluang Baru

| Kategori Kegagalan SL | Kriteria Matematis Otomatis | Makna di Pasar Nyata | Aksi Sistem & Peluang Baru |
| :--- | :--- | :--- | :--- |
| **`SL_WICK_STOPHUNT`** | `exit == SL` **AND** $\text{MFE}_{\text{post}, 12} \ge +1.5R$ | Arah analisis **BENAR**, tetapi entry terlalu dini atau SL terlalu sempit sehingga tersapu *liquidity sweep*. | **Peluang Baru:** Aktifkan pola **`RETEST_AFTER_SWEEP`** (tunggu harga menyapu level SL ritel dulu baru entry), atau naikkan *SL multiplier* ke persentil ke-85 dari distribusi $\text{MAE}_R$ trade yang menang. |
| **`SL_PROFIT_GIVEBACK`** | `exit == SL` **AND** $\text{MFE}_R \ge +0.85R$ | Posisi sudah profit besar namun berbalik penuh menjadi rugi `-1.0R`. | **Aksi Optimasi:** Turunkan pemicu **`BEP_ARMED`** pada rezim tersebut (mis. dari `+1.2R` ke `+0.9R`) atau aktifkan *partial close* lebih awal. |
| **`SL_ADVERSE_REGIME`** | `exit == SL` **AND** $\text{MFE}_R < +0.25R$ **AND** $\text{MFE}_{\text{post}, 12} < +0.5R$ | Entry langsung salah arah sejak awal (*adverse selection* / melawan makro / masuk tepat di *opposing Order Block*). | **Peluang Baru (Contrarian / Veto):** Tandai fitur $\mathbf{x}_{\text{entry}}$ sebagai kelas `0` di **Meta-Model** untuk memblokir setup serupa di masa depan. Jika klaster kegagalan memiliki tingkat SL $> 72\%$ pada *Out-of-Sample*, jadikan pemicu **Fade / Liquidity Trap Reversal**! |
| **`SL_SPREAD_OR_SHOCK`** | `exit == SL` **AND** ($\text{Spread} > 2.5 \times \text{Spread}_{\text{med}}$ **OR** jarak news $< 45\text{m}$) | SL terkena pelebaran *spread* rollover atau lonjakan berita makro tak terduga. | **Aksi Proteksi:** Perluas otomatis jendela *blackout* atau *max spread gate* pada jam UTC tersebut. |

### 1.3 Meta-Labeling Secondary ML Engine (`src/quant/meta_labeler.py`)

Mengadopsi arsitektur dua lapis Marcos López de Prado ([Referensi Python Meta-Labeling](https://github.com/Harkishan-99/Alternative-Bars/blob/master/strategy/meta-labeling.ipynb?ref=alpaca.markets)):

* **Lapis 1 (Primary Strategy — High Recall):** `XAUAlphaV3` & `BTCAlphaV2` menghasilkan kandidat arah (`side ∈ {+1, -1}`) tanpa terlalu mencekik jumlah sinyal.
* **Lapis 2 (Meta-Model — Precision & Bet Sizing):** Model klasifikasi biner (`LightGBM` berregularisasi kuat / `Calibrated Logistic Regression`) dilatih menggunakan **Purged K-Fold + Embargo** pada histori trade riil (label `1` jika net PnL $> +0.2R$, label `0` jika kena `SL`).
* **Output:** Probabilitas kalibrasi $p_{\text{win}} = P(y=1 \mid \mathbf{x}_{\text{entry}}) \in [0, 1]$.
* **Aturan Eksekusi & Ukuran Risiko Berbasis Meta-Labeling:**
  * $p_{\text{win}} < 0.48$: **VETO** (blokir trade — hindari pengulangan kesalahan historis).
  * $0.48 \le p_{\text{win}} < 0.58$: Eksekusi dengan ukuran risiko **`0.5×` base risk**.
  * $0.58 \le p_{\text{win}} < 0.70$: Eksekusi dengan ukuran risiko **`1.0×` base risk**.
  * $p_{\text{win}} \ge 0.70$: High-Conviction Setup → **`1.25×` base risk** (tetap di bawah *hard cap* `1.5%` ekuitas).
* **Anti-Overfitting Rule:** Meta-Model **dilarang** melakukan *retrain* setiap kali 1 trade kalah; *retrain* hanya dilakukan secara terjadwal (**rolling Walk-Forward setiap 30 hari / 50 trade OOS baru**) dengan validasi Brier Score & OOS AUC $> 0.56$.

---

## 2. Diagnosa: Mengapa Trade & Profit XAU/USD Masih Sangat Kecil?

Ketika XAU/USD berubah dari rugi menjadi *profit kecil dengan jumlah trade sangat sedikit*, ada **4 penyebab struktural yang terukur**:

1. **Filter Starvation (Terlalu Banyak Gerbang `AND` Berlapis):** Jika kamu menumpuk 6 gerbang ketat secara `AND` (`Killzone` AND `Sweep` AND `CHoCH` AND `VWAP Dist` AND `Macro DFII10` AND `TimeMachine`), probabilitas lolos gabungan menyusut drastis ($0.35 \times 0.4 \times 0.5 \times 0.5 \approx 3.5\%$), sehingga bot hanya mengambil 1–2 trade per bulan dan gagal melakukan *compounding*.
2. **Hanya Menunggu Pullback/Sweep — Melewatkan "Trend Day" & Swing Besar Emas:** Saat terjadi katalis makro (penurunan *10Y Real Yield `DFII10`* atau kejatuhan `DXY`), emas sering mengalami **trend expansion lurus tanpa pullback dalam ke VWAP**. Tanpa setup **Volatility Compression Breakout** dan **4H Swing Continuation**, sistem melewatkan pergerakan `$60–$180/oz` yang justru merupakan sumber profit utama emas.
3. **Pemotongan Profit Terlalu Dini (Early TP1 + Tight BEP):** Menutup `40–50%` posisi di `+1.0R` lalu segera menggeser sisa posisi ke BEP sering membuat sisa posisi tersapu *retest* normal di `$0`, sehingga rata-rata profit per trade menang ($\bar{R}_{\text{win}}$) menyusut ke `0.5R–0.7R`.
4. **Hambatan `0.01 Micro Lot` pada Modal Kecil (Rp10 Juta / \~\$625):** Pada `1H`/`4H`, jarak SL emas bisa mencapai `$15–$25/oz`. Pada `0.01 lot` (1 oz), risiko `$20` berarti `3.2%` dari modal `$625` — sehingga *capital guard* memblokir sebagian besar trade `1H`/`4H` yang sebenarnya paling *profitable*! *(Solusi: Dukung opsi `account_type: "STANDARD" | "CENT_NANO"` pada simulator/broker, di mana akun Cent/Micro-CFD memungkinkan pecahan `0.001 lot` / `0.1 oz` untuk modal Rp10 juta.)*

---

## 3. Solusi Profitabilitas XAU/USD: 4-Regime Gold Playbook (`XAUAlphaV3`)

Alih-alih menumpuk gerbang `AND`, ubah arsitektur XAU/USD menjadi **Regime Router (`OR` antar-setup sesuai kondisi pasar)** di mana sistem memilih **playbook yang paling cocok dengan kondisi market saat itu**:

### 3.1 Intermarket Macro Core (Gold–DXY–US10Y Real Yield Matrix)

Mengacu pada riset korelasi emas institusional ([FXNX Rolling 90-Day Betas](https://fxnx.com/en/blog/xauusd-correlation-data-rolling-90-day-betas-market-regime); [Gold Correlation DXY & US10Y](https://medium.com/@fxmbrand/the-gold-correlation-strategy-how-to-trade-xauusd-using-dxy-and-us10y-daily-workflow-83bcdd8e4fb5)):

* Secara historis, XAU/USD memiliki beta negatif rata-rata `-0.60` s.d. `-0.85` terhadap `DXY` dan korelasi negatif kuat terhadap **10Y TIPS Real Yield (`DFII10`)**.
* **Aturan Praktis Intermarket:**
  * `DXY` downtrend (`Close < EMA20`) + `US10Y / DFII10` melandai/turun = **Green Light Aggressive Long (`1.0×`–`1.25×` size)**.
  * `DXY` breakout naik + `US10Y / DFII10` naik bersamaan = **Macro Headwind** → blokir *breakout Long* baru, izinkan *Short* atau *standby*.
  * **SMT (Smart Money Tool) Divergence:** Jika `XAU/USD` membuat *Lower Low* tetapi `DXY` **gagal** membuat *Higher High* → indikasi *Bear Trap* pada emas (**High-Conviction Bullish Reversal Signal**).

### 3.2 Empat Playbook XAU/USD Berbasis Rezim (`src/strategies/xau_alpha_v3.py`)

| Rezim Market Saat Itu | Kondisi Deteksi Otomatis | Setup yang Diaktifkan | Target R:R & Struktur Exit |
| :--- | :--- | :--- | :--- |
| **1. Volatility Squeeze / Trend Day** | `TTM Squeeze` (BB di dalam KC) lepas pada **London/NY Open** + $\text{ADX}_{14}$ naik + `DXY`/`US10Y` mendukung. | **`XAU_BREAKOUT` (`15m`/`1H`):** Entry pada *close* menembus *Donchian(20)* atau *Opening Range 30m* dengan $\text{RVOL} \ge 1.3$. | `SL = 1.6 × ATR`; `TP1 (25%) @ +1.5R + BEP`; `TP2 (40%) @ +3.0R`; `Runner (35%)` *Chandelier Exit*. |
| **2. Manipulation / Sweep Day** | Harga menyapu `Asian High/Low` atau `PDH/PDL` di Killzone (`07:00–10:30` / `12:30–16:30 UTC`) + *wick rejection* $\ge 40\%$. | **`XAU_SWEEP_SMT` (`15m`):** Entry setelah `CHoCH` atau *SMT Divergence* terhadap `DXY` pada *retest FVG/OB*. | `SL = Sweep Wick + 0.3 × ATR`; `TP1 (30%) @ VWAP / +1.2R + BEP`; `TP2 (50%) @ Opposite Range / +2.5R`; `Runner (20%)`. |
| **3. Low-Volatility Range Day** | $\text{ADX}_{14, \text{1H}} < 18$ dan $\text{KER}_{20} < 0.22$ di luar hari berita besar. | **`XAU_VWAP_MEANREV` (`15m`):** Hanya entry di deviasi ekstrem ($\pm 2.0\sigma$ VWAP / *Value Area High-Low*) + *RSI(14) divergence*. | `SL = 1.4 × ATR`; `TP1 (60%) @ Session VWAP`; `TP2 (40%) @ Opposite Band` (tanpa *runner*). |
| **4. Multi-Day Macro Swing** | `1D` & `4H` searah + `DFII10` Real Yield turun + CFTC COT *Managed Money* tidak *crowded* ($< 85\%$). | **`XAU_SWING_4H` (`4H`):** Entry pada *pullback* ke `4H EMA 20 / Order Block` untuk menangkap tren `$60–$150/oz`. | `SL = 2.0 × ATR (4H)`; `TP1 (25%) @ +2.0R + BEP`; `TP2 (35%) @ +3.5R`; `Runner (40%) @ 4H SuperTrend`. *(Wajib hitung biaya **overnight swap**!)* |

**Catatan Kritis Kenaikan Profitabilitas:** Mengubah porsi `TP1` dari `40% @ +1.0R` menjadi **`25% @ +1.2R–1.5R`** dan membiarkan `35–40%` berjalan di *runner* (`SuperTrend` / `Chandelier Exit`) menjaga *win rate* tetap sehat sambil menaikkan rata-rata $\bar{R}_{\text{win}}$ dari `~0.8R` ke `~1.8R–2.4R`.

---

## 4. Jaminan Kejujuran Data & Ketahanan Real-Money 6–12 Bulan ke Depan

Sebagai praktisi kuantitatif, **kejujuran mutlak diperlukan di sini**: di pasar nyata, **tidak ada strategi yang dijamin selalu punya grafik lurus identik setiap bulan selama 6–12 bulan** karena rezim makro (suku bunga, geopolitik, volatilitas) selalu bergeser. Namun, kita **bisa memastikan backtest bukan "angka bohongan"** dan memaksimalkan peluang performa 6–12 bulan tetap konsisten lewat **6 Gerbang Sertifikasi Real-Money**:

### 4.1 6-Gate Real-Money Certification Suite (`src/backtest/certification.py`)

| Gate | Pengujian Wajib | Kriteria Lulus (WAJIB PASS sebelum Real Money) |
| :---: | :--- | :--- |
| **G1** | **Real Data + Full Friction Audit** | 100% data historis riil (`dukascopy-go` XAU bid/ask + `Binance Vision` BTC), sudah memasukkan **spread variabel**, **komisi maker/taker**, **slippage**, **perpetual funding 8h (BTC)**, dan **overnight swap fee (XAU swing)**, serta *worst-case intrabar SL fill*. |
| **G2** | **2× Cost & Slippage Stress Test** | Gandakan seluruh biaya spread & slippage menjadi `2.0×` normal. Strategi **WAJIB tetap Profitable** (`PF > 1.15`, `Net Return > 0`). |
| **G3** | **Parameter Stability ($\pm 15\%$ Perturbation)** | Ubah setiap parameter kunci (`ATR mult`, `EMA`, `ADX`, `BEP R`) sebesar `-15%` dan `+15%`. Jika profit langsung ambruk, berarti strategi *overfit* (*rejected*). |
| **G4** | **Multi-Year Walk-Forward OOS (2020–2026)** | Gabungan seluruh periode **Out-of-Sample** (6 tahun lintas rezim *bull, bear, sideways, high-rate*) mencapai: `OOS PF >= 1.25`, `OOS Expectancy >= +0.20R`, `Max DD <= 15%`, dan `Total Trades >= 150` per aset. |
| **G5** | **Monte Carlo Drawdown Resilience (10,000x Reshuffle)** | Acak urutan trade 10.000 kali (*bootstrap*) untuk mengukur *95th Percentile Max Drawdown*. Modal (mis. Rp10 juta) wajib bertahan di bawah batas psikologis (`Max DD 95% < 22%`) tanpa *risk of ruin*. |
| **G6** | **Live Alpha-Decay & CUSUM Drift Watchdog** | Selama 6–12 bulan berjalan *live*, sistem menghitung *rolling 30-trade expectancy* & *CUSUM drift*. Jika performa live jatuh $> 2\sigma$ di bawah distribusi OOS backtest: (1) turunkan risiko otomatis ke **`0.25%`**, (2) kirim alert kritis ke Telegram, (3) jadwalkan **Walk-Forward Re-Calibration** (bukan *panic stop* atau *martingale*). |

---

## 5. Programming Specifications & Schemas (v5 Additions)

### 5.1 Modul Baru yang Ditambahkan ke `rt-market`

```text
src/
├── analytics/
│   ├── loss_autopsy.py             # MAE, MFE, Post-SL Counterfactual MFE & 4-Bucket Failure Taxonomy
│   └── drift_watchdog.py           # Live 6-12m Rolling Expectancy & CUSUM Alpha-Decay Monitor
├── quant/
│   └── meta_labeler.py             # Secondary LightGBM/LogReg Meta-Model (Purged K-Fold + Embargo)
├── strategies/
│   └── xau_alpha_v3.py             # 4-Regime Gold Playbook (Breakout, Sweep+SMT, VWAP MeanRev, 4H Swing)
└── backtest/
    └── certification.py            # 6-Gate Real-Money Stress Suite (2x Cost, ±15% Perturb, 10k MC DD)
```

### 5.2 Pydantic v2 Schemas (`src/core/schemas.py` Additions)

```python
from datetime import datetime
from typing import Dict, Literal, Optional
from pydantic import BaseModel, Field

class LossAutopsyRecord(BaseModel):
    trade_id: int
    asset: Literal["XAU/USD", "BTC/USDT"]
    setup_name: str
    exit_reason: str
    realized_r: float
    mae_r: float
    mfe_r: float
    post_sl_mfe_12bars_r: float
    failure_bucket: Literal[
        "WIN_OR_BEP",
        "SL_WICK_STOPHUNT",
        "SL_PROFIT_GIVEBACK",
        "SL_ADVERSE_REGIME",
        "SL_SPREAD_OR_SHOCK",
    ]
    entry_features: Dict[str, float]
    actionable_insight: str

class MetaLabelPrediction(BaseModel):
    primary_side: Literal[1, -1]
    prob_win: float = Field(..., ge=0.0, le=1.0)
    decision: Literal["VETO", "HALF_SIZE", "FULL_SIZE", "HIGH_CONVICTION"]
    size_multiplier: float = Field(..., ge=0.0, le=1.25)
    model_trained_until_utc: datetime
    oos_brier_score: float

class CertificationReport(BaseModel):
    asset: str
    passed_all_gates: bool
    gate_results: Dict[str, bool]  # G1..G6
    oos_profit_factor: float
    oos_expectancy_r: float
    stress_2x_cost_pf: float
    param_perturbation_min_pf: float
    mc_95th_max_dd_pct: float
    live_ready_verdict: Literal["CERTIFIED_FOR_LIVE", "NEEDS_CALIBRATION", "REJECTED_OVERFIT"]
```

---

## 6. Phased Implementation Roadmap (Untuk Gemini 4 Carbon)

### Sprint 1 — Post-Mortem Loss Autopsy & Root-Cause Dashboard (Hari 1–3)

1. Implementasikan `src/analytics/loss_autopsy.py` untuk memproses seluruh `TradeRecord` historis (termasuk yang kena SL), menghitung `MAE_R`, `MFE_R`, dan `post_sl_mfe_12bars_r`, lalu mengelompokkannya ke 4 *failure bucket*.
2. Tambahkan panel **"Loss Autopsy & Failure Insights"** di UI Backtest Lab yang menampilkan persentase SL per kategori (`Wick Stop-Hunt %`, `Profit Giveback %`, `Adverse Regime %`, `Spread/Shock %`) beserta rekomendasi kalibrasi berbasis data.
3. **Acceptance Criteria:** Setiap SL dalam backtest 2020–2026 memiliki label *failure bucket* dan *entry context vector* tersimpan rapi di DB/Parquet.

### Sprint 2 — `XAUAlphaV3` (4-Regime Playbook) + Intermarket SMT & Overnight Swap Model (Hari 4–7)

1. Implementasikan `src/strategies/xau_alpha_v3.py` dengan Regime Router (`OR` antar 4 setup: `XAU_BREAKOUT`, `XAU_SWEEP_SMT`, `XAU_VWAP_MEANREV`, `XAU_SWING_4H`), konfirmasi `DXY`/`DFII10` + *SMT Divergence*, serta rasio exit baru (`25% TP1 / 40% TP2 / 35% Runner`).
2. Tambahkan pemodelan **overnight swap fee** di `multiyear_engine.py` untuk posisi `XAU_SWING_4H` yang menginap serta dukungan `account_type: "CENT_NANO"` (`0.001 lot`) agar modal Rp10 juta tidak terblokir *micro-lot floor*.
3. **Acceptance Criteria:** Jumlah trade OOS XAU/USD meningkat ke $\ge 150$ trade (2020–2026) dengan kenaikan *net return*, `OOS PF >= 1.25`, dan `Expectancy >= +0.20R`.

### Sprint 3 — Meta-Labeling Secondary ML Layer (Purged K-Fold + Embargo) (Hari 8–11)

1. Implementasikan `src/quant/meta_labeler.py` (`LightGBM` + kalibrasi probabilitas) yang dilatih dari hasil `LossAutopsyRecord` secara *rolling Walk-Forward* (nol *data leakage*).
2. Uji perbandingan **Primary Strategy Only vs. Primary + Meta-Labeling** pada data OOS 2020–2026.
3. **Acceptance Criteria:** Meta-Labeling berhasil menurunkan jumlah *false positive* (`SL_ADVERSE_REGIME`) minimal `25%` dan menaikkan *OOS Sharpe Ratio* serta *Profit Factor* secara konsisten.

### Sprint 4 — 6-Gate Real-Money Certification & Live 6–12m Drift Watchdog (Hari 12–15)

1. Implementasikan `src/backtest/certification.py` (`G1`–`G5`: Real Bid/Ask + Swap, `2×` Cost Stress, `±15%` Parameter Perturbation, Multi-Year OOS WFA, 10,000x Monte Carlo DD).
2. Implementasikan `src/analytics/drift_watchdog.py` (`G6`: *rolling 30-trade live expectancy* + *CUSUM drift* auto-throttling ke `0.25%` risk + notifikasi Telegram untuk jadwal *Walk-Forward re-fit*).
3. **Acceptance Criteria:** Strategi hanya mendapatkan status `CERTIFIED_FOR_LIVE` jika seluruh 6 gerbang lulus; setelah itu jalankan *paper forward-test* 14–30 hari dengan *parity log* sebelum mengaktifkan uang riil bertahap (mulai risiko `0.5%` per trade).
# PRD & Quantitative Blueprint v6: Forex/Crypto Leverage Engine, Precision Candlestick Confluence, SL-to-Profit Recovery & Multi-Year Autonomous Survival (`rt-market`)

**Document Version:** 6.0\
**Target Repository:** `https://github.com/xDzaky/rt-market` (Referensi commit terbaru: `5e9f2832ceaa88bf8d38f0207c40cf28e50c70f4`)\
**Target Coding Agent:** **Gemini 4 Carbon**\
**Objectives:**

1. Meluruskan realitas matematis **Stop-Loss vs. Leverage** agar sistem tidak pernah terkena *Margin Call / Stop-Out* saat ditinggal berbulan-bulan hingga bertahun-tahun.
2. Membangun **Forex & Crypto Leverage + Margin Engine** lengkap dengan kalkulasi *lot*, *required margin*, *effective leverage*, dan proteksi likuidasi untuk modal Rp10 juta (XAU/USD & BTC/USDT).
3. Menambahkan **Context-Gated Candlestick Pattern Engine** (`Pin Bar`, `Engulfing`, `Displacement FVG`) + **SL-to-Profit Active Recovery Loop** (`Post-Sweep Re-Entry` & `Structural Flip`) untuk meminimalkan SL dan mendongkrak profit XAU/USD secara signifikan.
4. Membangun **Autonomous Multi-Year Survival Architecture** (*Champion–Challenger Monthly Walk-Forward*, *Tiered Circuit Breakers*, dan *High-Water Mark Compounding*) agar sistem siap berjalan mandiri dalam jangka panjang.

*(Catatan Transparansi: Akses pembacaan langsung ke halaman diff GitHub commit `5e9f2832` masih dibatasi oleh kebijakan sistem di sesi ini. Jika kamu ingin saya mengaudit angka trade log atau baris kode dari commit tersebut secara langsung, silakan unggah file CSV hasil backtest atau tempelkan ringkasannya di chat.)*

---

## 1. Prinsip Jujur Praktisi: Mengapa "0% Stop-Loss" Justru Menghancurkan Akun Leverage

Sebelum menulis kode v6, ada satu hukum besi manajemen risiko yang **wajib dikunci di dalam arsitektur sistem**:

> **Tidak ada strategi real-money yang legal dan tahan bertahun-tahun dengan `0% Stop-Loss`.** Strategi yang mencoba menghilangkan SL (dengan menghapus SL, melebarkan SL tanpa batas, atau *martingale / averaging down* di akun Forex/Crypto ber-leverage) akan terlihat memiliki *win rate* 95–99% di backtest pendek, lalu **menghabiskan 100% modal Rp10 juta (Stop-Out / Liquidated)** pada satu kejadian *flash crash* atau *macro gap*.

**Pendekatan Kuantitatif yang Benar untuk "Minimal SL + Maksimal Profit" Jangka Panjang:**

* **Stop-Loss kecil yang disiplin (`0.75%–1.0%` ekuitas) adalah asuransi nyawa akun** agar modal Rp10 juta bertahan melewati ribuan trade dalam 1–3 tahun.
* Cara meminimalkan frekuensi SL secara organik (tanpa menipu backtest) adalah:
  1. **Sniper Entry Precision:** Hanya masuk saat *candlestick rejection/displacement* terkonfirmasi di zona likuiditas kunci + arah makro/order flow mendukung (menaikkan *Win Rate* organik ke `55%–68%`).
  2. **Smart Post-SL Recovery:** Mengubah kasus `SL_WICK_STOPHUNT` menjadi peluang *Second-Chance Re-Entry* berprobabilitas tinggi.
  3. **Asymmetric Payoff (`Runner`):** Membiarkan pemenang berlari jauh (`+2.5R` s.d. `+5.0R`) sehingga 1 trade menang menutup 2–4 kali SL kecil.

---

## 2. Forex & Crypto Leverage, Margin & Stop-Out Protection Engine (`src/execution/leverage_margin.py`)

Mengacu pada standar kalkulasi margin & posisi Forex XAU/USD ([RRFX Leverage XAUUSD](https://rrfx.co.id/news/leverage-xauusd); [9X Markets Position Sizing](https://9xmarkets.com/en-int/forex-position-sizing/); [VexPro Trading Calculator](https://vexprofx.com/en/tools/trading-calculator)): **Account Leverage** (`1:100`, `1:200`, `1:500` di Forex; `5x–20x` di BTC Perp) **hanya menentukan seberapa kecil margin yang dikunci broker—BUKAN menentukan risiko kerugian per trade!** Risiko kerugian tetap dikendalikan penuh oleh **ukuran lot dan jarak Stop-Loss**.

### 2.1 Formulasi Matematis Spread-Adjusted Sizing & Margin

1. **Modal dalam USD:**

   $$
   E_{\text{USD}} = \frac{E_{\text{IDR}}}{\text{FX}_{\text{USD/IDR}}} \quad (\text{contoh: } \text{Rp10.000.000} / 16.000 = \$625.00)
   $$
2. **Spread-Adjusted Position Sizing (XAU/USD Forex & BTC/USDT Perp):** Karena posisi *Buy* masuk di harga `Ask` dan SL tereksekusi di harga `Bid`, *spread* wajib ditambahkan ke jarak SL ([9X Markets](https://9xmarkets.com/en-int/forex-position-sizing/)):

   $$
   \text{RiskUSD} = E_{\text{USD}} \cdot r \cdot m_{\text{meta}}, \quad d_{\text{eff}} = |P_{\text{entry}} - P_{\text{SL}}| + \text{Spread}_{\text{est}}
   $$
   * **XAU/USD (Forex CFD):**

     $$
     \text{Lots}_{\text{XAU}} = \left\lfloor \frac{\text{RiskUSD}}{d_{\text{eff}} \cdot \text{ContractSize}} \right\rfloor_{\text{lot\_step}}
     $$
     * Akun `STANDARD / ECN`: `ContractSize = 100 oz`, `lot_step = 0.01` (`min_lot = 0.01` = 1 oz).
     * Akun `CENT / MICRO`: `ContractSize = 1 oz` (atau `min_lot = 0.001` = 0.1 oz) — **sangat direkomendasikan untuk modal Rp10 juta** agar bisa mengeksekusi setup `1H`/`4H` XAU/USD dengan SL `$15–$30` tanpa terblokir batas risiko `1%`!
   * **BTC/USDT (Perpetual Futures):**

     $$
     \text{Qty}_{\text{BTC}} = \left\lfloor \frac{\text{RiskUSD}}{d_{\text{eff}}} \right\rfloor_{0.0001}
     $$
3. **Required Margin, Effective Leverage & Liquidation Safety Gate:**

   $$
   \text{Notional} = \text{Units} \cdot P_{\text{entry}}, \quad \text{Margin}_{\text{req}} = \frac{\text{Notional}}{L_{\text{acct}}}, \quad L_{\text{eff}} = \frac{\text{Notional}}{E_{\text{USD}}}
   $$

   $$
   \text{MarginLevel (\%)} = \frac{E_{\text{USD}}}{\sum \text{Margin}_{\text{req}}} \times 100\%
   $$
   * **Hard Safety Guardrails (Anti-Liquidation):**
     * `FreeMargin >= 70% × Equity` (selalu menyisakan bantalan margin besar).
     * `Effective Leverage (L_eff) <= 10.0x` untuk XAU/USD dan `<= 5.0x` untuk BTC/USDT (meski *account leverage* diset `1:200` atau `10x`).
     * **Liquidation Distance Rule:** Jarak harga ke level *Stop-Out* broker (mis. Margin Level `50%`–`80%` di Forex atau *Maintenance Margin* di Crypto) wajib $\ge 3.5 \times d_{\text{SL}}$.

---

## 3. Context-Gated Candlestick & Price Action Sniper Engine (`src/quant/price_action.py`)

Salah satu alasan utama masih banyak trade terkena SL dan profit XAU/USD kecil adalah masuk berdasarkan persilangan indikator (*lagging*) tanpa melihat **konfirmasi perilaku candlestick di level likuiditas kunci**. Mengacu pada riset *price action* kuantitatif ([Equiti Pin Bar Strategy](https://www.equiti.com/sc-en/news/trading-ideas/pin-bar-trading-strategy/); [QuantifiedStrategies Engulfing Backtest](https://www.quantifiedstrategies.com/engulfing-trading-candlestick-pattern-backtest/); [ACY Pin Bar Confirmation](https://acy.com/en/market-news/education/bullish-and-bearish-pin-bar-candlestick-complete-guide-trading-reversal-confirmations-r-c-114457/)): **pola candlestick hanya memiliki *edge* statistik jika muncul tepat di Key Liquidity Level** (`Session VWAP`, `PDH/PDL`, `Asian High/Low`, `Weekly Open`, `Order Block`, atau `Volume Profile POC/VAH/VAL`).

### 3.1 Formulasi Matematis 4 Pola Candlestick Konfirmasi (Non-Repainting, Bar Close Only)

Definisikan untuk setiap candle tertutup $t$: $\text{Range}_t = H_t - L_t$, $\text{Body}_t = |C_t - O_t|$, $\text{UpperWick}_t = H_t - \max(O_t, C_t)$, $\text{LowerWick}_t = \min(O_t, C_t) - L_t$.

1. **Bullish / Bearish Rejection Pin Bar (`PIN_BAR`):**
   * *Bullish Pin Bar (di Support/Demand/VWAP):*

     $$
     \frac{\text{LowerWick}_t}{\text{Range}_t} \ge 0.65 \;\land\; \frac{\text{Body}_t}{\text{Range}_t} \le 0.25 \;\land\; \text{Range}_t \ge 0.8 \cdot \text{ATR}_{14}
     $$
   * *Bearish Pin Bar (di Resistance/Supply/PDH):* Simetris pada $\text{UpperWick}_t \ge 0.65 \cdot \text{Range}_t$.
2. **Volume-Confirmed Engulfing (`ENGULFING_VOL`):**
   * *Bullish Engulfing:* $C_{t-1} < O_{t-1} \;\land\; C_t > O_{t-1} \;\land\; O_t \le C_{t-1} \;\land\; \text{RVOL}_t \ge 1.25$.
   * *Bearish Engulfing:* $C_{t-1} > O_{t-1} \;\land\; C_t < O_{t-1} \;\land\; O_t \ge C_{t-1} \;\land\; \text{RVOL}_t \ge 1.25$.
3. **Displacement Marubozu + Fair Value Gap (`DISPLACEMENT_FVG`):**
   * *Bullish Displacement:* $\frac{C_t - O_t}{\text{Range}_t} \ge 0.72 \;\land\; \text{Range}_t \ge 1.3 \cdot \text{ATR}_{14} \;\land\; L_{t+1} > H_{t-1}$ (menciptakan FVG yang menjadi zona *limit entry* presisi!).
4. **Inside Bar Volatility Compression Breakout (`IB_BREAKOUT`):**
   * $H_{t-1} < H_{t-2} \;\land\; L_{t-1} > L_{t-2}$, diikuti candle $t$ yang *close* menembus $H_{t-2}$ (Long) atau $L_{t-2}$ (Short) searah tren `4H`/`1D` dengan $\text{RVOL}_t \ge 1.3$.

### 3.2 Upgrade Timeframe & Profitabilitas XAU/USD (Mengatasi Profit Kecil)

Mengapa profit XAU/USD sering kecil di timeframe rendah (`5m/15m`)? Karena biaya *spread + komisi* memakan 20–35% profit kotor pada target kecil, sementara *wick* intraday sering menyapu SL.

* **Konfigurasi Timeframe Optimal XAU/USD (Selectable di UI):**
  * **Mode A — Intraday Sniper (`1D` Macro → `1H` Key Zones → `15m` Candlestick Trigger):** Fokus hanya pada London & NY Killzone (`07:00–10:30` & `12:30–16:30 UTC`), target `+1.5R / +2.8R / Runner`.
  * **Mode B — Multi-Day Swing (`1W`/`1D` Macro → `4H` Structure & Order Block → `1H` Candlestick Trigger):** Menangkap pergerakan besar `$40–$140/oz` dengan rasio biaya spread $< 3\%$ dari TP, target `TP1 (25%) @ +1.8R + BEP`, `TP2 (35%) @ +3.5R`, `Runner (40%) @ 4H SuperTrend`.
* **Confluence Gate Scoring (Meminimalkan SL Tanpa *Filter Starvation*):** Sistem memakai **Weighted Confluence Points (0–100)** di mana entry tereksekusi jika skor $\ge 65$ (sehingga 1 indikator yang sedang netral tidak membunuh setup bagus, tetapi setup tanpa konfirmasi struktur/candlestick otomatis ditolak):
  * `HTF Bias + Macro (DXY/DFII10)` = **30 poin**
  * `Key Level / SMC Structure (OB, PDH/PDL, VWAP, SMT)` = **25 poin**
  * `Candlestick Confirmation (Pin Bar / Engulfing / FVG)` = **20 poin**
  * `Volume / Order Flow (RVOL, OBV, CVD, Funding)` = **15 poin**
  * `Meta-Labeler Win Probability (p_win >= 0.55)` = **10 poin**

---

## 4. SL-to-Profit Active Recovery & Learning Engine (`src/analytics/sl_recovery.py`)

Setiap kali posisi terkena Stop-Loss, sistem menjalankan **2 Mekanisme Cerdas** (secara real-time maupun di backtest) untuk mengubah kegagalan menjadi peluang profit yang terukur—**tanpa pernah memakai Martingale**:

### 4.1 Real-Time Tactical Recovery (Maksimal 1× per Setup — Anti-Overtrading)

1. **Post-Sweep Second-Chance Re-Entry (`SECOND_CHANCE_SWEEP`):**
   * **Kondisi Pemicu:** Posisi asli baru saja kena SL (`<= 3 bar` yang lalu), lalu harga segera berbalik dan mencetak **`PIN_BAR` atau `ENGULFING_VOL`** yang **close kembali ke dalam zona struktur asli** (membuktikan SL tadi murni *liquidity grab / stop-hunt*).
   * **Aksi:** Buka **1× Re-Entry** searah posisi awal dengan risiko **`0.75×` base risk** (bukan `2×` martingale!), SL diletakkan di balik ujung ekstrem *sweep wick* baru (`+ 0.25 × ATR`).
   * **Batasan:** Maksimal 1× *re-entry* per level harga; jika *re-entry* juga kena SL, zona tersebut dianggap **hangus (*invalidated*)** selama 24 jam.
2. **Displacement Structural Flip (`STRUCTURAL_FLIP`):**
   * **Kondisi Pemicu:** SL ditembus oleh **`DISPLACEMENT_FVG`** berlawanan arah dengan $\text{RVOL} \ge 1.8$ yang sekaligus mencetak **`CHoCH`** baru, **DAN** arah makro (`DXY`/`DFII10` untuk XAU atau `CVD` untuk BTC) mendukung arah baru tersebut.
   * **Aksi:** Sistem otomatis membatalkan bias lama dan menempatkan sinyal evaluasi arah sebaliknya (*retest FVG*) dengan ukuran risiko **`0.75×` base risk**.

### 4.2 Strategic Loss Memory (Monthly Walk-Forward Meta-Labeling)

* Setiap SL dicatat ke `loss_autopsy_log` dengan *entry feature vector* dan 4 *failure bucket* (`SL_WICK_STOPHUNT`, `SL_PROFIT_GIVEBACK`, `SL_ADVERSE_REGIME`, `SL_SPREAD_OR_SHOCK`).
* Pada akhir setiap bulan, **Meta-Labeler** memperbarui probabilitas $p_{\text{win}}(\mathbf{x})$ menggunakan *Purged K-Fold Walk-Forward* sehingga kombinasi fitur yang sering memicu `SL_ADVERSE_REGIME` secara otomatis di-**VETO** pada bulan-bulan berikutnya.

---

## 5. Arsitektur Autonomous Multi-Year Survival (Modal Rp10 Juta Ditinggal Berbulan-Bulan s.d. Bertahun-Tahun)

Agar kamu dapat menjalankan sistem dengan modal awal **Rp10.000.000** secara otomatis 24/7 selama **6–36 bulan** tanpa harus memantau chart setiap jam, tambahkan **4 Lapisan Proteksi Otonom** (`src/live/autonomous_guard.py`):

1. **Tiered Automatic Circuit Breakers:**
   * **Daily Drawdown `-2.0%`:** Stop entry baru hingga `00:00 UTC` besok (posisi terbuka tetap dikelola SL/TP/BEP).
   * **Weekly Drawdown `-5.0%`:** Stop entry baru hingga Senin `00:00 UTC` + kirim laporan *Loss Autopsy* mingguan ke Telegram.
   * **Monthly Drawdown `-10.0%`:** Aktifkan **`AUTO_PAUSE_SAFE_MODE`** (tidak ada trade baru sampai kamu meninjau laporan audit & menekan `/resume` di Telegram).
2. **Champion–Challenger Monthly Self-Calibration (Anti-Decay):**
   * Setiap tanggal 1 pukul `00:30 UTC`, worker otomatis melatih kandidat *Challenger* (Meta-Model + kalibrasi SL/BEP dari *MAE/MFE* 12 bulan terakhir).
   * *Challenger* **HANYA menggantikan *Champion*** jika lulus seluruh 6 Gerbang Sertifikasi (`2× Cost Stress`, `±15% Parameter Stability`, `OOS PF > Champion`, dan `Max DD <= Champion`). Jika gagal, sistem tetap menjalankan *Champion* yang sudah terbukti.
3. **High-Water Mark Compounding & Drawdown De-Risking:**
   * Risiko dasar `1.0%` dihitung dari ekuitas saat ini (*compounding* otomatis saat modal tumbuh dari Rp10 juta → Rp15 juta → Rp25 juta).
   * Jika ekuitas turun `> 4%` dari *all-time high (High-Water Mark)*, risiko otomatis turun ke **`0.5%`** hingga *High-Water Mark* baru tercapai (memotong ekor *drawdown* secara drastis).
4. **Portfolio Allocation Split (XAU/USD + BTC/USDT):**
   * Menjalankan kedua aset secara paralel (karena saat XAU *sideways*, BTC sering *trending* dan sebaliknya) dengan batas eksposur total simultan maksimal `2.0%` risiko lintas aset (mis. maks 1 posisi aktif XAU `1.0%` + 1 posisi aktif BTC `1.0%`).

---

## 6. Programming Specifications & Schemas (v6 Additions)

```python
# src/core/schemas.py (v6 Additions)
from typing import Literal, Optional
from pydantic import BaseModel, Field

class LeverageAccountConfig(BaseModel):
    initial_balance: float = Field(10_000_000.0, gt=0)
    currency: Literal["IDR", "USD"] = "IDR"
    usd_idr_rate: float = Field(16_000.0, gt=0)
    xau_account_type: Literal["STANDARD_100OZ", "CENT_MICRO_1OZ"] = "CENT_MICRO_1OZ"
    xau_account_leverage: int = Field(200, ge=10, le=500)
    btc_account_leverage: int = Field(10, ge=1, le=50)
    max_effective_leverage_xau: float = Field(10.0, le=20.0)
    max_effective_leverage_btc: float = Field(5.0, le=10.0)
    min_free_margin_pct: float = Field(70.0, ge=50.0, le=95.0)
    risk_per_trade_pct: float = Field(1.0, ge=0.25, le=1.5)

class CandlestickSignal(BaseModel):
    pattern: Literal["NONE", "PIN_BAR", "ENGULFING_VOL", "DISPLACEMENT_FVG", "IB_BREAKOUT"]
    direction: Literal[1, -1, 0]
    at_key_level: bool
    key_level_type: Optional[str] = None  # "VWAP", "PDH_PDL", "ASIAN_HL", "ORDER_BLOCK", "VP_POC"
    rvol: float
    wick_ratio: float
    confidence_points: float = Field(..., ge=0.0, le=20.0)

class SLRecoveryAction(BaseModel):
    triggered_by_trade_id: int
    recovery_type: Literal["NONE", "SECOND_CHANCE_SWEEP", "STRUCTURAL_FLIP"]
    direction: Literal[1, -1, 0]
    risk_multiplier: float = Field(0.75, le=0.75)  # Dilarang > 1.0 (Anti-Martingale)
    new_sl_price: float
    reason: str
```

---

## 7. Phased Implementation Roadmap (Untuk Gemini 4 Carbon)

### Sprint 1 — Forex/Crypto Leverage & Margin Engine + UI Settings (Hari 1–3)

1. Implementasikan `src/execution/leverage_margin.py` (mendukung setting `xau_account_leverage`, `btc_account_leverage`, `xau_account_type: STANDARD | CENT_MICRO`, *spread-adjusted sizing*, *effective leverage cap*, dan *liquidation distance guard*).
2. Tambahkan kontrol **Leverage, Account Type (Standard / Cent-Micro), dan Timeframe Selector (`15m` Sniper / `1H` Swing / `4H` Macro)** di UI Dashboard & Backtest Lab.
3. **Acceptance Criteria:** Unit test memverifikasi bahwa pada modal `Rp10.000.000` dengan `L_acct = 1:200`, risiko aktual saat SL tetap persis `<= 1.0%`, `Free Margin >= 70%`, dan jarak likuidasi selalu `>= 3.5 × SL`.

### Sprint 2 — Context-Gated Candlestick Engine & XAU Multi-Timeframe Sniper Upgrade (Hari 4–6)

1. Implementasikan `src/quant/price_action.py` (`PIN_BAR`, `ENGULFING_VOL`, `DISPLACEMENT_FVG`, `IB_BREAKOUT` yang hanya aktif di *Key Liquidity Levels*).
2. Ubah *scoring gate* `XAUAlphaV3` menjadi **Weighted Confluence Points (0–100, threshold `>= 65`)** dan aktifkan **Mode B (`1H` Swing + `4H` Structure)** berdampingan dengan **Mode A (`15m` Killzone Sniper)**.
3. **Acceptance Criteria:** Backtest multi-tahun XAU/USD (2020–2026, data riil Dukascopy + *swap fee*) menunjukkan peningkatan jelas pada **Win Rate (`>= 52%`)**, **Jumlah Trade (`>= 180` trade)**, **OOS Profit Factor (`>= 1.35`)**, dan **Net Return IDR** dibanding versi sebelumnya.

### Sprint 3 — SL-to-Profit Active Recovery (`SECOND_CHANCE_SWEEP` & `STRUCTURAL_FLIP`) (Hari 7–9)

1. Implementasikan `src/analytics/sl_recovery.py` dengan batas ketat **maksimal 1× recovery per zona** dan **anti-martingale cap (`<= 0.75×` base risk)**.
2. Uji *ablation* pada backtest 2020–2026: bandingkan **Tanpa Recovery vs. Dengan Recovery** untuk memastikan fitur ini benar-benar menurunkan *net drawdown* dan menaikkan *Profit Factor* di *Out-of-Sample* (bukan menambah *loss*).

### Sprint 4 — Autonomous Multi-Year Guardrails & Champion–Challenger Deployment (Hari 10–13)

1. Implementasikan `src/live/autonomous_guard.py` (*Tiered Circuit Breakers* `-2% / -5% / -10%`, *High-Water Mark Drawdown De-Risking*, dan *Monthly Champion–Challenger Walk-Forward Self-Audit*).
2. Jalankan simulasi penuh **6 Tahun (2020–2026)** dengan modal awal **`Rp10.000.000`** berjalan otomatis pada gabungan portofolio **XAU/USD + BTC/USDT**, pastikan seluruh **6 Gerbang Sertifikasi (`2× Cost`, `±15% Perturb`, `10k MC Max DD < 20%`)** lulus sebelum transisi dari *14-Day Live Paper Parity* ke uang riil.
# Metodologi Kuantitatif & Formulasi Sinyal

Seluruh sub-skor faktor dinormalisasi ke rentang standar $[-1.0, +1.0]$ sebelum digabungkan menjadi **Composite Signal Score** $S_{\text{total}} \in [-100, +100]$.

---

## 1. Enam Faktor Confluence

### 1.1 Trend Filter ($S_{\text{trend}}$) — `src/quant/signal_scorer.py`
* **Higher-Timeframe EMA 50/200 Alignment ($B_{\text{HTF}}$):**
  Untuk $\tau \in \{\text{1W}, \text{1D}\}$:
  * $+1.0$ jika $C_t > \text{EMA}_{50} > \text{EMA}_{200}$
  * $+0.5$ jika $C_t > \text{EMA}_{200}$ dan $\text{EMA}_{50} \le \text{EMA}_{200}$
  * $-0.5$ jika $C_t < \text{EMA}_{200}$ dan $\text{EMA}_{50} \ge \text{EMA}_{200}$
  * $-1.0$ jika $C_t < \text{EMA}_{50} < \text{EMA}_{200}$
  $$B_{\text{HTF}} = 0.40 \cdot b_{\text{1W}} + 0.60 \cdot b_{\text{1D}}$$
* **SuperTrend(10, 3) pada `4H` ($ST_{\text{4H}} \in \{-1, +1\}$):**
  $$S_{\text{trend}} = 0.65 \cdot B_{\text{HTF}} + 0.35 \cdot ST_{\text{4H}}$$

### 1.2 Momentum & Volatility Breakout ($S_{\text{mom}}$) — `src/quant/indicators.py`
* $m_{\text{RSI}} = \text{clip}((\text{RSI}_{14} - 50) / 25, -1, 1)$
* $m_{\text{MACD}} = \tanh(\text{Hist}_t / (0.25 \cdot \text{ATR}_{14,t}))$
* **Causal 5-Bar Pivot Divergence ($d_{\text{div}} \in \{-0.25, 0, +0.25\}$):** Pivot pada indeks $p$ hanya dikonfirmasi setelah $p + 2 \le t$ (nol *look-ahead*).
* **Overextension Penalty:** Jika $\text{RSI}_{14} > 75$ saat sinyal positif (atau $< 25$ saat negatif), skor dikurangi $0.30$ kecuali terjadi *volume-confirmed breakout* ($\text{RVOL} > 1.3$ + pelepasan Bollinger/Squeeze).
* **TTM Squeeze Multiplier:** Ketika `SqueezeOn[t-1] == True` dan `SqueezeOn[t] == False` (`BB(20,2)` lepas dari dalam `KC(20,1.5)`), skor momentum dikalikan **$1.2\times$**.

### 1.3 Institutional Order Flow ($S_{\text{flow}}$) — `src/quant/orderflow.py`
* **Gold (`XAU/USD`):**
  * Session/Weekly Anchored VWAP: $v_{\text{vwap}} = \tanh((C_t - \text{VWAP}_t) / \text{ATR}_{14,t})$
  * OBV 10-bar slope + Relative Volume $\text{RVOL}_t = V_t / \text{SMA}_{20}(V)$ + Volume Profile (`POC`, `VAH`, `VAL` 70% Value Area)
  * $S_{\text{flow, XAU}} = \text{clip}(0.50 \cdot v_{\text{vwap}} + 0.30 \cdot \text{sign}(\Delta \text{OBV}_{10}) \cdot \min(\text{RVOL}_t / 1.5, 1) + 0.20 \cdot v_{\text{VP}}, -1, 1)$
  * Diberi *session liquidity multiplier* `1.10×` saat **London–NY Overlap (`12:00–16:00 UTC`)**.
* **Bitcoin (`BTC/USDT`):**
  * Cumulative Volume Delta $\text{CVD}_t = \text{CVD}_{t-1} + (V_{\text{taker\_buy}} - V_{\text{taker\_sell}})$
  * 30-day Funding Rate Z-score $z_{\text{FR}} = (\text{FR}_t - \mu_{30d}) / \sigma_{30d}$ (penalti kontrarian ekstra bila $z_{\text{FR}} > +2.0$)
  * $S_{\text{flow, BTC}} = \text{clip}(0.45 \cdot \tanh(z_{\text{CVD}}) + 0.35 \cdot s_{\text{OI\_price}} - 0.20 \cdot \text{clip}(z_{\text{FR}}/3, -1, 1), -1, 1)$

### 1.4 Fundamental & Macro/On-Chain ($S_{\text{fund}}$)
* **Gold (`XAU/USD`):** $S_{\text{fund, XAU}} = 0.45 \cdot f_{\text{ry}} + 0.35 \cdot f_{\text{usd}} + 0.20 \cdot f_{\text{cot}}$
  * $f_{\text{ry}} = -\tanh(\Delta \text{DFII10}_{20} / 0.20)$, $f_{\text{usd}} = -\tanh(\text{ROC}_{20}(\text{DTWEXBGS}) / 0.02)$
  * 52-week `COT_Index` dengan proteksi kontrarian bila posisi Managed Money terlalu padat (`> 0.90` / `< 0.10`).
* **Bitcoin (`BTC/USDT`):** $S_{\text{fund, BTC}} = 0.35 \cdot f_{\text{etf}} + 0.25 \cdot f_{\text{ex}} + 0.20 \cdot f_{\text{mvrv}} + 0.20 \cdot f_{\text{liq}}$
  * $\text{NetLiquidity}_t = \text{WALCL}_t - \text{WTREGEN}_t - \text{RRPONTSYD}_t$
  * MVRV Z-Score: `< 1.0 => +0.8`, `1.0–3.5 => 0.0`, `> 5.0 => -0.8`.

### 1.5 Kronos K-Line Forecast ($S_{\text{kronos}}$) — `vendor/kronos/model.py`
* Tokenisasi geometri candlestick (*log-return, body ratio, upper/lower wick, relative volume*) pada jendela kausal $L = 256$ bar untuk memproyeksikan $H = 12$ bar ke depan:
  $$S_{\text{kronos}} = \tanh\left(\frac{\hat{C}_{t+12} - C_t}{1.5 \cdot \text{ATR}_{14, t}}\right)$$

### 1.6 Financial NLP News Sentiment ($S_{\text{news}}$) — `src/quant/sentiment_finbert.py`
* Setiap berita diberi skor $s_i = P_i(\text{pos}) - P_i(\text{neg}) \in [-1, +1]$ lalu diagregasi dengan peluruhan eksponensial *half-life* $\lambda = 6$ jam (berita masa depan $t_i > t$ selalu diabaikan):
  $$S_{\text{news}}(t) = \frac{\sum_i s_i \cdot w_{\text{source}, i} \cdot e^{-\ln(2)\cdot(t - t_i)/6}}{\sum_i w_{\text{source}, i} \cdot e^{-\ln(2)\cdot(t - t_i)/6}}$$

---

## 2. Bobot Komposit & Hard Gates

| Komponen | Bobot `XAU/USD` | Bobot `BTC/USDT` |
| :--- | :---: | :---: |
| $S_{\text{trend}}$ | `0.25` | `0.22` |
| $S_{\text{fund}}$ | `0.25` | `0.23` |
| $S_{\text{flow}}$ | `0.18` | `0.23` |
| $S_{\text{mom}}$ | `0.12` | `0.12` |
| $S_{\text{kronos}}$ | `0.10` | `0.12` |
| $S_{\text{news}}$ | `0.10` | `0.08` |

**Aturan Klasifikasi & Hard Gates:**
* **`STRONG_BUY`:** $S_{\text{total}} \ge +60$ **AND** $B_{\text{HTF}} > 0$ **AND** `BLACKOUT_MODE == False`
* **`BUY`:** $+35 \le S_{\text{total}} < +60$ **AND** $B_{\text{HTF}} \ge 0$ **AND** `BLACKOUT_MODE == False`
* **`NEUTRAL`:** $-35 < S_{\text{total}} < +35$ **OR** `BLACKOUT_MODE == True` **OR** bertentangan dengan bias $B_{\text{HTF}}$
* **`SELL`:** $-60 < S_{\text{total}} \le -35$ **AND** $B_{\text{HTF}} \le 0$ **AND** `BLACKOUT_MODE == False`
* **`STRONG_SELL`:** $S_{\text{total}} \le -60$ **AND** $B_{\text{HTF}} < 0$ **AND** `BLACKOUT_MODE == False`

---

## 3. Manajemen Risiko ATR & Portofolio

* **Stop-Loss Distance:** `1.5 × ATR_14_H1` (XAU standar), `2.0 × ATR_14_H1` (XAU sesi NY volatil & BTC).
* **Take-Profit Ladder (Blended R:R = 1:2.20):**
  * `TP1` (`1.5 × d_SL`): Ambil 40%, geser SL ke breakeven.
  * `TP2` (`2.5 × d_SL`): Ambil 40%.
  * `TP3` (20% sisa): Trailing stop mengikuti garis `SuperTrend(10,3)` pada `1H`/`4H`.
* **Position Sizing:** $\text{Qty} = (E \cdot r) / (d_{\text{SL}} \cdot \text{ContractMultiplier})$ dengan $r \in [0.5\%, 1.0\%]$.
* **Cross-Asset Correlation Cap:** Bila $\rho_{30}(\text{XAU}, \text{BTC}) > 0.65$ dan XAU serta BTC membuka arah sama, risiko dikurangi **30%** secara otomatis.
* **Portfolio Allocation:** Bobot **Hierarchical Risk Parity (HRP)** dan **95% Historical CVaR** dihitung dari matriks return harian XAU & BTC (`src/risk/portfolio_skfolio.py`).

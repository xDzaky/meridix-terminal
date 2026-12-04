# Laporan Backtest V15 Multi-Horizon Dual-Book (HYPER_5X): Jan – Nov 2026

**Periode:** `2026-01-01 -> 2026-12-03` (11 Bulan, 100% Pure Real 1H & 4H `XAU/USD` & `BTC/USDT`)  
**Risk per Trade:** `Short-Term=5.0%` · `Long-Term=12.5%`  
**Indikator & Metode:** `MMXM / Inversion FVG` · `SuperTrend + 20 EMA` · `RSI 60-80 / 20-40 Engulfing` · `MFI(14) + 20 EMA` · `ICT Order Block & Breaker Reversal` · `Cycle Theory + Large HVN Walls + SP500/DXY` · `5/9 EMA Scalping Crossover` · `Rolling Session VWAP Cross` · `Bollinger Bands (20, 2)` · `CCI (20) Momentum (+/-100)` · `Avoid-to-Trade-News Spike Cool-Down Retest` · `Strong Reversal (Trendline + Engulfing + Flag)` · `Support/Resistance Break & Retest`  
**Aturan Eksekusi:** HTF 1D/4H trend alignment + Weekly VWAP + Early-BEP shield (+0.45R) + Wall-aware SL/TP + Avoid-to-Trade-News cool-down + Self-learning SL archive.  
**Modal Awal:** `Rp10,000,000` -> **Modal Akhir:** **`Rp708,745,569` (`+6987.46%`)**  
**Total Trades:** `568` (`Short-Term=462`, `Long-Term=106`) | **Win/BEP:** **`68.49%`** | **Full SL:** `31.51%` | **PF:** **`1.68`** | **Max DD:** `87.56%` | **MC95 DD:** `66.15%` | **6-Gate:** `NEEDS_CALIBRATION`

## 1. Perbandingan Short-Term vs High-Stake Long-Term

| Horizon | Trades | Win/BEP % | SL Rate % | Profit Factor | Kontribusi PnL (Rp) |
|---|---:|---:|---:|---:|---:|
| **`SHORT_TERM`** | 462 | **`73.4%`** | `26.6%` | **1.41** | Rp+133,072,569 |
| **`LONG_TERM`** | 106 | **`47.2%`** | `52.8%` | **1.56** | Rp+565,673,000 |

## 2. Top-8 Single Trades Terbesar (Profit Puluhan % per Trade!)

| Horizon | Aset | Side | Signal | Open -> Close (UTC) | R-Mult | Return % Akun | PnL (Rp) |
|---|---|---|---|---|---:|---:|---:|
| `LONG_TERM` | `BTC/USDT` | **SHORT** | `4H_LT_SUPERTREND_MFI_EMA20` | `11-07 -> 11-23` | **`+4.51R`** | **`+56.41%`** | **Rp+326,769,611** |
| `LONG_TERM` | `BTC/USDT` | **SHORT** | `4H_LT_SUPERTREND_MFI_EMA20` | `11-05 -> 11-23` | **`+3.77R`** | **`+47.12%`** | **Rp+185,537,287** |
| `LONG_TERM` | `XAU/USD` | **SHORT** | `4H_LT_SUPERTREND_MFI_EMA20` | `11-12 -> 11-23` | **`+2.37R`** | **`+29.65%`** | **Rp+90,039,280** |
| `LONG_TERM` | `BTC/USDT` | **SHORT** | `4H_LT_SUPERTREND_MFI_EMA20` | `06-23 -> 07-02` | **`+2.16R`** | **`+26.95%`** | **Rp+64,875,676** |
| `LONG_TERM` | `XAU/USD` | **SHORT** | `4H_LT_SUPERTREND_MFI_EMA20` | `11-11 -> 11-23` | **`+3.26R`** | **`+26.46%`** | **Rp+63,530,033** |
| `LONG_TERM` | `BTC/USDT` | **SHORT** | `4H_LT_SUPERTREND_MFI_EMA20` | `05-27 -> 06-14` | **`+4.21R`** | **`+52.62%`** | **Rp+45,257,560** |
| `SHORT_TERM` | `BTC/USDT` | **SHORT** | `ICT_LIQ_HUNT_OB+CCI_20_MOMENTUM` | `11-24 -> 11-25` | **`+0.93R`** | **`+4.66%`** | **Rp+43,016,561** |
| `LONG_TERM` | `BTC/USDT` | **SHORT** | `4H_LT_SUPERTREND_MFI_EMA20` | `06-18 -> 07-02` | **`+1.53R`** | **`+19.14%`** | **Rp+38,668,725** |

## 3. Breakdown Bulanan Januari – November 2026 (11 Bulan)

| Bulan | Trades | SL | Win/BEP % | Net PnL (Rp) | Return % | PF |
|---|---:|---:|---:|---:|---:|---:|
| `2026-01` | 19 | 4 | **`78.9%`** | Rp+2,608,807 | **`+26.09%`** | `1.91` |
| `2026-02` | 54 | 17 | **`68.5%`** | Rp+13,711,641 | **`+108.75%`** | `1.61` |
| `2026-03` | 48 | 13 | **`72.9%`** | Rp+33,243,669 | **`+126.30%`** | `2.77` |
| `2026-04` | 50 | 21 | **`58.0%`** | Rp-23,075,311 | **`-38.74%`** | `0.53` |
| `2026-05` | 64 | 24 | **`62.5%`** | Rp-9,167,597 | **`-25.12%`** | `0.75` |
| `2026-06` | 76 | 14 | **`81.6%`** | Rp+136,548,623 | **`+499.79%`** | `3.08` |
| `2026-07` | 52 | 24 | **`53.8%`** | Rp-86,569,729 | **`-52.83%`** | `0.69` |
| `2026-08` | 48 | 15 | **`68.8%`** | Rp+21,505,704 | **`+27.82%`** | `1.46` |
| `2026-09` | 46 | 20 | **`56.5%`** | Rp-23,819,570 | **`-24.11%`** | `0.67` |
| `2026-10` | 43 | 14 | **`67.4%`** | Rp-7,520,061 | **`-10.03%`** | `0.9` |
| `2026-11` | 66 | 12 | **`81.8%`** | Rp+661,083,007 | **`+979.87%`** | `2.95` |
| `2026-12` | 2 | 1 | **`50.0%`** | Rp-19,803,614 | **`-2.72%`** | `0.18` |
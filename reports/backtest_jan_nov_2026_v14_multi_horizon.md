# Laporan Backtest V14 Multi-Horizon Dual-Book (MAX_ALPHA_LONGTERM): Jan – Nov 2026

**Periode:** `2026-01-01 -> 2026-11-30` (11 Bulan, 100% Pure Real 1H & 4H `XAU/USD` & `BTC/USDT`)  
**Risk per Trade:** `Short-Term=1.5%` · `Long-Term=3.5%`  
**Indikator & Metode:** `MMXM / Inversion FVG` · `SuperTrend + 20 EMA` · `RSI 60-80 / 20-40 Engulfing` · `MFI(14) + 20 EMA` · `ICT Order Block & Breaker Reversal` · `Cycle Theory + Large HVN Walls + SP500/DXY`  
**Aturan Eksekusi:** HTF 1D/4H trend alignment + Weekly VWAP + Early-BEP shield (+0.45R) + Wall-aware SL/TP + Avoid-to-Trade-News cool-down + Self-learning SL archive.  
**Modal Awal:** `Rp10,000,000` -> **Modal Akhir:** **`Rp36,862,416` (`+268.62%`)**  
**Total Trades:** `539` (`Short-Term=433`, `Long-Term=106`) | **Win/BEP:** **`67.16%`** | **Full SL:** `32.84%` | **PF:** **`1.49`** | **Max DD:** `48.33%` | **MC95 DD:** `29.35%` | **6-Gate:** `NEEDS_CALIBRATION`

## 1. Perbandingan Short-Term vs High-Stake Long-Term

| Horizon | Trades | Win/BEP % | SL Rate % | Profit Factor | Kontribusi PnL (Rp) |
|---|---:|---:|---:|---:|---:|
| **`SHORT_TERM`** | 433 | **`72.1%`** | `27.9%` | **1.28** | Rp+6,474,190 |
| **`LONG_TERM`** | 106 | **`47.2%`** | `52.8%` | **1.56** | Rp+20,388,226 |

## 2. Top-8 Single Trades Terbesar (Profit Puluhan % per Trade!)

| Horizon | Aset | Side | Signal | Open -> Close (UTC) | R-Mult | Return % Akun | PnL (Rp) |
|---|---|---|---|---|---:|---:|---:|
| `LONG_TERM` | `BTC/USDT` | **SHORT** | `4H_LT_SUPERTREND_MFI_EMA20` | `11-07 -> 11-23` | **`+4.51R`** | **`+15.80%`** | **Rp+5,228,868** |
| `LONG_TERM` | `BTC/USDT` | **SHORT** | `4H_LT_SUPERTREND_MFI_EMA20` | `11-05 -> 11-23` | **`+3.77R`** | **`+13.20%`** | **Rp+3,858,837** |
| `LONG_TERM` | `BTC/USDT` | **LONG** | `4H_LT_SUPERTREND_MFI_EMA20` | `08-18 -> 08-28` | **`+7.26R`** | **`+16.51%`** | **Rp+3,008,864** |
| `LONG_TERM` | `BTC/USDT` | **SHORT** | `4H_LT_SUPERTREND_MFI_EMA20` | `05-27 -> 06-14` | **`+4.21R`** | **`+14.74%`** | **Rp+2,944,588** |
| `LONG_TERM` | `BTC/USDT` | **SHORT** | `4H_LT_SUPERTREND_MFI_EMA20` | `05-18 -> 06-14` | **`+4.32R`** | **`+15.11%`** | **Rp+2,622,563** |
| `LONG_TERM` | `XAU/USD` | **SHORT** | `4H_LT_SUPERTREND_MFI_EMA20` | `11-12 -> 11-23` | **`+2.37R`** | **`+8.30%`** | **Rp+2,241,782** |
| `LONG_TERM` | `BTC/USDT` | **SHORT** | `4H_LT_SUPERTREND_MFI_EMA20` | `06-23 -> 07-02` | **`+2.16R`** | **`+7.55%`** | **Rp+2,111,427** |
| `LONG_TERM` | `BTC/USDT` | **SHORT** | `4H_LT_SUPERTREND_MFI_EMA20` | `01-22 -> 02-06` | **`+4.52R`** | **`+15.81%`** | **Rp+1,944,017** |

## 3. Breakdown Bulanan Januari – November 2026 (11 Bulan)

| Bulan | Trades | SL | Win/BEP % | Net PnL (Rp) | Return % | PF |
|---|---:|---:|---:|---:|---:|---:|
| `2026-01` | 25 | 6 | **`76.0%`** | Rp+1,492,106 | **`+14.92%`** | `2.15` |
| `2026-02` | 44 | 15 | **`65.9%`** | Rp+2,524,265 | **`+21.97%`** | `1.68` |
| `2026-03` | 48 | 14 | **`70.8%`** | Rp+3,194,385 | **`+22.79%`** | `2.07` |
| `2026-04` | 41 | 17 | **`58.5%`** | Rp-2,225,873 | **`-12.93%`** | `0.55` |
| `2026-05` | 50 | 22 | **`56.0%`** | Rp-1,561,550 | **`-10.42%`** | `0.66` |
| `2026-06` | 75 | 13 | **`82.7%`** | Rp+11,091,850 | **`+82.63%`** | `3.91` |
| `2026-07` | 51 | 24 | **`52.9%`** | Rp-4,768,770 | **`-19.45%`** | `0.62` |
| `2026-08` | 44 | 18 | **`59.1%`** | Rp+1,482,286 | **`+7.51%`** | `1.31` |
| `2026-09` | 41 | 20 | **`51.2%`** | Rp-1,931,979 | **`-9.10%`** | `0.64` |
| `2026-10` | 47 | 17 | **`63.8%`** | Rp-1,641,918 | **`-8.51%`** | `0.7` |
| `2026-11` | 73 | 11 | **`84.9%`** | Rp+19,207,614 | **`+108.80%`** | `4.49` |
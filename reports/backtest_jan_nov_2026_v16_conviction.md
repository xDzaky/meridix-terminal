# Laporan Backtest V16 Conviction Multi-Horizon (V16_CONVICTION): Jan – Nov 2026

**Periode:** `2026-01-01 -> 2026-12-03` (11 Bulan, 100% Pure Real 1H & 4H `XAU/USD` & `BTC/USDT`)  
**Risk per Trade:** `Short-Term=5.0%–12.0% (dynamic)%` · `Long-Term=10.0%–15.0% (dynamic)%`  
**Indikator & Metode:** `MMXM / Inversion FVG` · `SuperTrend + 20 EMA` · `RSI 60-80 / 20-40 Engulfing` · `MFI(14) + 20 EMA` · `ICT Order Block & Breaker Reversal` · `Cycle Theory + Large HVN Walls + SP500/DXY` · `5/9 EMA Scalping Crossover` · `Rolling Session VWAP Cross` · `Bollinger Bands (20, 2)` · `CCI (20) Momentum (+/-100)` · `Avoid-to-Trade-News Spike Cool-Down Retest` · `Strong Reversal (Trendline + Engulfing + Flag)` · `Support/Resistance Break & Retest` · `Simple Price Action: Double Top (M) / Double Bottom (W) Retest` · `SMC Bearish/Bullish Order Block + FVG + BOS Retrace` · `Volume Profile High-VP Area (POC) + Trendline Breakout Retest` · `100 Moving Average + High Volume Profile Confluence`  
**Aturan Eksekusi:** Strict >=2 confluence gate + ADX>=18 + Early-BEP Shield (+0.28R ST / +0.45R LT) + Dynamic Conviction Sizing (5% base -> 8%–15% high confirmation) + Self-Learning Archive.  
**Modal Awal:** `Rp10,000,000` -> **Modal Akhir:** **`Rp71,578,464` (`+615.78%`)**  
**Total Trades:** `325` (`Short-Term=253`, `Long-Term=72`) | **Win/BEP:** **`81.85%`** | **Full SL:** `18.15%` | **PF:** **`1.66`** | **Max DD:** `63.08%` | **MC95 DD:** `48.47%` | **6-Gate:** `NEEDS_CALIBRATION`

## 1. Perbandingan Short-Term vs High-Stake Long-Term

| Horizon | Trades | Win/BEP % | SL Rate % | Profit Factor | Kontribusi PnL (Rp) |
|---|---:|---:|---:|---:|---:|
| **`LONG_TERM`** | 72 | **`77.8%`** | `22.2%` | **1.11** | Rp+9,264,906 |
| **`SHORT_TERM`** | 253 | **`83.0%`** | `17.0%` | **1.78** | Rp+52,313,557 |

## 2. Top-8 Single Trades Terbesar (Profit Puluhan % per Trade!)

| Horizon | Aset | Side | Signal | Open -> Close (UTC) | R-Mult | Return % Akun | PnL (Rp) |
|---|---|---|---|---|---:|---:|---:|
| `LONG_TERM` | `BTC/USDT` | **SHORT** | `4H_LT_SUPERTREND_MFI_EMA20` | `11-12 -> 11-23` | **`+3.79R`** | **`+37.93%`** | **Rp+21,625,605** |
| `SHORT_TERM` | `XAU/USD` | **SHORT** | `ICT_LIQ_HUNT_OB+SUPPORT_BREAK_RETEST+CCI_20_MOMENTUM` | `11-11 -> 11-23` | **`+3.50R`** | **`+28.02%`** | **Rp+10,060,409** |
| `SHORT_TERM` | `XAU/USD` | **SHORT** | `SUPPORT_BREAK_RETEST+CCI_20_MOMENTUM` | `11-12 -> 11-23` | **`+3.25R`** | **`+16.26%`** | **Rp+7,477,008** |
| `LONG_TERM` | `BTC/USDT` | **SHORT** | `4H_LT_SUPERTREND_MFI_EMA20` | `01-29 -> 02-06` | **`+3.50R`** | **`+34.96%`** | **Rp+6,667,767** |
| `SHORT_TERM` | `XAU/USD` | **SHORT** | `ICT_LIQ_HUNT_OB+STRONG_REVERSAL_FLAG+CCI_20_MOMENTUM` | `03-18 -> 03-20` | **`+1.97R`** | **`+15.74%`** | **Rp+4,357,307** |
| `SHORT_TERM` | `XAU/USD` | **SHORT** | `SUPERTREND_EMA20+VWAP_CROSS` | `11-11 -> 11-23` | **`+3.94R`** | **`+12.81%`** | **Rp+4,079,001** |
| `SHORT_TERM` | `XAU/USD` | **SHORT** | `RSI_60_80_ENGULF+STRONG_REVERSAL_FLAG` | `11-19 -> 11-23` | **`+1.33R`** | **`+6.68%`** | **Rp+3,567,583** |
| `SHORT_TERM` | `BTC/USDT` | **SHORT** | `RSI_60_80_ENGULF+ICT_LIQ_HUNT_OB+BREAKER_REVERSAL` | `11-20 -> 11-21` | **`+1.29R`** | **`+10.09%`** | **Rp+2,905,996** |

## 3. Breakdown Bulanan Januari – November 2026 (11 Bulan)

| Bulan | Trades | SL | Win/BEP % | Net PnL (Rp) | Return % | PF |
|---|---:|---:|---:|---:|---:|---:|
| `2026-01` | 13 | 1 | **`92.3%`** | Rp+8,014,081 | **`+80.14%`** | `8.72` |
| `2026-02` | 29 | 6 | **`79.3%`** | Rp+8,125,294 | **`+45.11%`** | `1.94` |
| `2026-03` | 26 | 4 | **`84.6%`** | Rp+7,144,759 | **`+27.33%`** | `1.73` |
| `2026-04` | 26 | 10 | **`61.5%`** | Rp-13,889,303 | **`-41.73%`** | `0.19` |
| `2026-05` | 30 | 7 | **`76.7%`** | Rp-5,491,443 | **`-28.31%`** | `0.35` |
| `2026-06` | 53 | 6 | **`88.7%`** | Rp+11,890,542 | **`+85.52%`** | `2.91` |
| `2026-07` | 21 | 2 | **`90.5%`** | Rp+1,152,972 | **`+4.47%`** | `1.43` |
| `2026-08` | 30 | 5 | **`83.3%`** | Rp-590,884 | **`-2.19%`** | `0.9` |
| `2026-09` | 22 | 6 | **`72.7%`** | Rp-4,581,554 | **`-17.38%`** | `0.32` |
| `2026-10` | 26 | 4 | **`84.6%`** | Rp+321,243 | **`+1.48%`** | `1.05` |
| `2026-11` | 48 | 8 | **`83.3%`** | Rp+49,195,455 | **`+222.65%`** | `3.3` |
| `2026-12` | 1 | 0 | **`100.0%`** | Rp+287,303 | **`+0.40%`** | `3.0` |
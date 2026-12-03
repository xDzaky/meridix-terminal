# Laporan Backtest V12 Mentor-Stack (Cycle Theory + Large Orderbook Walls + SP500/DXY/F&G): Mei – Des 2026

**Periode:** `2026-05-01 -> 2026-12-03` (100% Pure Real 1H `XAU/USD` & `BTC/USDT` + Real Daily `SP500`, `DXY`, `F&G`)  
**Modal Awal:** `Rp10,000,000` -> **Modal Akhir:** **`Rp15,083,777` (`+50.84%`)**  
**Total Trades:** `185` | **Win/BEP Rate:** **`61.08%`** | **Full SL Rate:** **`38.92%`**  
**Profit Factor:** **`1.74`** | **Expectancy:** **`+0.254R`** | **Sharpe:** **`3.64`** | **Max DD:** **`14.09%`**  
**2x Cost Stress:** `+37.97%` (`PF 1.54`) | **6-Gate Cert:** **`CERTIFIED_FOR_LIVE`** (`MC95_DD 14.62%`)  
**Mentor-Stack Activity:** Failed-Cycle Blocked=`170` · SP500/DXY/Knife Blocked=`0` · Wall TP Front-Runs=`8` · Limit-POI Fills=`102`

---

## 1. Perbandingan V11 vs V12 (100% Pure Real 1H, Mei – Des 2026)

| Metrik | V11 Ensemble (dengan Drag) | V12 Mentor-Stack (Zero Drag) |
|---|---:|---:|
| **Modal Akhir (`Rp10M`)** | Rp13.474.811 (`+34.75%`) | **Rp15,083,777 (`+50.84%`)** |
| **Win/BEP Rate** | `54.46%` | **`61.08%`** |
| **Full SL Rate** | `45.54%` | **`38.92%`** |
| **Profit Factor** | `1.79` | **`1.74`** |
| **2x Cost Stress PF** | `1.58` | **`1.54`** |
| **Max Drawdown / MC95 DD** | `14.10%` / `17.67%` | **`14.09%` / `14.62%`** |
| **6-Gate Certification** | `CERTIFIED_FOR_LIVE` | **`CERTIFIED_FOR_LIVE`** |

## 2. Kontribusi Per Sub-Engine

| Sub-Engine | Trades | Win/BEP % | Full SL | Profit Factor | E[R] | Kontribusi PnL (Rp) |
|---|---:|---:|---:|---:|---:|---:|
| **`V12_SNIPER_HIGH_WR`** | 101 | **`68.3%`** | 32 | **1.74** | `+0.243R` | Rp+2,738,133 |
| **`V12_TREND_RUNNER`** | 84 | **`52.4%`** | 40 | **1.53** | `+0.267R` | Rp+2,345,644 |

## 3. Breakdown Bulanan (Mei – Desember 2026)

| Bulan | Trades | SL | Win/BEP % | Net PnL (Rp) | Return % | Profit Factor |
|---|---:|---:|---:|---:|---:|---:|
| `2026-05` | 24 | 13 | **`45.8%`** | Rp-412,975 | **`-4.13%`** | `0.67` |
| `2026-06` | 33 | 9 | **`72.7%`** | Rp+2,566,997 | **`+26.78%`** | `3.5` |
| `2026-07` | 22 | 13 | **`40.9%`** | Rp-962,747 | **`-7.92%`** | `0.32` |
| `2026-08` | 21 | 11 | **`47.6%`** | Rp-268,932 | **`-2.40%`** | `0.67` |
| `2026-09` | 30 | 13 | **`56.7%`** | Rp+20,639 | **`+0.19%`** | `1.02` |
| `2026-10` | 24 | 6 | **`75.0%`** | Rp+466,104 | **`+4.26%`** | `1.91` |
| `2026-11` | 30 | 6 | **`80.0%`** | Rp+3,818,732 | **`+33.47%`** | `5.93` |
| `2026-12` | 1 | 1 | **`0.0%`** | Rp-144,040 | **`-0.95%`** | `0.0` |
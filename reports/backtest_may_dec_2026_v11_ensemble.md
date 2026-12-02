# Laporan Backtest V11 Multi-Engine Ensemble: Mei – Desember 2026 (100% Pure Real 1H)

**Periode:** `2026-05-01 -> 2026-12-03` (100% Pure Real 1H: `XAU/USD`, `XAG/USD`, `BTC/USDT`, `ETH/USDT`)  
**Modal Awal:** `Rp10,000,000` -> **Modal Akhir:** **`Rp13,474,811` (`+34.75%`)**  
**Total Trades:** `101` (`12.6/bln`) | **Win/BEP Rate:** **`54.46%`** | **Full SL Rate:** **`45.54%`**  
**Profit Factor:** **`1.79`** | **Expectancy:** **`+0.305R`** | **Sharpe:** **`2.9`** | **Max DD:** **`14.1%`**  
**2x Cost Stress:** `+26.69%` (`PF 1.58`) | **6-Gate Cert:** **`CERTIFIED_FOR_LIVE`** (`MC95_DD 17.67%`)

---

## 1. Kontribusi Per Sub-Engine (Uncorrelated Portfolio)

| Sub-Engine | Trades | Win/BEP % | Full SL | Profit Factor | E[R] | Kontribusi PnL (Rp) |
|---|---:|---:|---:|---:|---:|---:|
| **`V10_TREND_SMC`** | 84 | **`52.4%`** | 40 | **1.78** | `+0.393R` | Rp+3,629,408 |
| **`V11_VWAP_MEANREV`** | 2 | **`0.0%`** | 2 | **0.0** | `-1.024R` | Rp-128,216 |
| **`V11_COINT_PAIRS`** | 15 | **`73.3%`** | 4 | **0.92** | `-0.012R` | Rp-26,381 |

---

## 2. Breakdown Bulanan Portfolio V11 (Mei – Desember 2026)

| Bulan | Trades | SL | Win/BEP % | Net PnL (Rp) | Return % | Profit Factor |
|---|---:|---:|---:|---:|---:|---:|
| `2026-05` | 14 | 10 | **`28.6%`** | Rp-389,461 | **`-3.89%`** | `0.55` |
| `2026-06` | 17 | 5 | **`70.6%`** | Rp+2,306,381 | **`+24.00%`** | `4.48` |
| `2026-07` | 11 | 9 | **`18.2%`** | Rp-1,006,907 | **`-8.45%`** | `0.04` |
| `2026-08` | 11 | 7 | **`36.4%`** | Rp-268,206 | **`-2.46%`** | `0.49` |
| `2026-09` | 16 | 8 | **`50.0%`** | Rp+251,752 | **`+2.37%`** | `1.45` |
| `2026-10` | 17 | 4 | **`76.5%`** | Rp-4,213 | **`-0.04%`** | `0.99` |
| `2026-11` | 14 | 2 | **`85.7%`** | Rp+2,735,682 | **`+25.12%`** | `9.99` |
| `2026-12` | 1 | 1 | **`0.0%`** | Rp-150,216 | **`-1.10%`** | `0.0` |

---

## 3. Sample 25 Trade Terbaru (Oktober – Desember 2026)

| Waktu Close (UTC) | Engine | Instrumen | Side | Exit | R-Mult | PnL (Rp) | Saldo (Rp) |
|---|---|---|---|---|---:|---:|---:|
| `2026-10-15 00:00` | `V10_TREND_SMC` | `XAU/USD` | **SHORT** | `BEP` | `+0.33R` | Rp+24,559 | Rp10,928,647 |
| `2026-10-15 14:00` | `V10_TREND_SMC` | `BTC/USDT` | **SHORT** | `BEP` | `+0.30R` | Rp+22,376 | Rp10,951,023 |
| `2026-10-17 12:00` | `V11_COINT_PAIRS` | `BTC/ETH` | **LONG_SPREAD** | `SL` | `-0.01R` | Rp-534 | Rp10,950,489 |
| `2026-10-18 01:00` | `V10_TREND_SMC` | `BTC/USDT` | **SHORT** | `SL` | `-1.14R` | Rp-85,200 | Rp10,865,289 |
| `2026-10-20 14:00` | `V10_TREND_SMC` | `XAU/USD` | **SHORT** | `SL` | `-1.03R` | Rp-76,380 | Rp10,788,909 |
| `2026-10-21 11:00` | `V11_COINT_PAIRS` | `XAU/XAG` | **LONG_SPREAD** | `MEAN_REVERT_TP` | `-1.03R` | Rp-54,016 | Rp10,734,892 |
| `2026-10-21 17:00` | `V11_COINT_PAIRS` | `XAU/XAG` | **LONG_SPREAD** | `SL` | `-0.03R` | Rp-1,570 | Rp10,733,323 |
| `2026-10-22 02:00` | `V10_TREND_SMC` | `BTC/USDT` | **LONG** | `BEP` | `+0.29R` | Rp+21,244 | Rp10,754,566 |
| `2026-10-22 08:00` | `V11_COINT_PAIRS` | `XAU/XAG` | **LONG_SPREAD** | `SL` | `-0.24R` | Rp-12,583 | Rp10,741,984 |
| `2026-10-27 13:00` | `V10_TREND_SMC` | `XAU/USD` | **SHORT** | `TP1_TP2` | `+2.01R` | Rp+147,361 | Rp10,889,345 |
| `2026-11-02 16:00` | `V10_TREND_SMC` | `XAU/USD` | **SHORT** | `BEP` | `+0.32R` | Rp+23,782 | Rp10,913,127 |
| `2026-11-07 05:00` | `V10_TREND_SMC` | `BTC/USDT` | **SHORT** | `TP1_TP2` | `+2.18R` | Rp+162,371 | Rp11,075,498 |
| `2026-11-08 22:00` | `V10_TREND_SMC` | `BTC/USDT` | **SHORT** | `TP1_TP2` | `+2.44R` | Rp+184,440 | Rp11,259,938 |
| `2026-11-11 17:00` | `V10_TREND_SMC` | `BTC/USDT` | **SHORT** | `BEP` | `+0.28R` | Rp+33,104 | Rp11,293,043 |
| `2026-11-12 20:00` | `V11_COINT_PAIRS` | `BTC/ETH` | **LONG_SPREAD** | `SL` | `-0.03R` | Rp-2,202 | Rp11,290,840 |
| `2026-11-13 07:00` | `V10_TREND_SMC` | `BTC/USDT` | **SHORT** | `TP3_RUNNER` | `+3.55R` | Rp+420,866 | Rp11,711,707 |
| `2026-11-15 02:00` | `V10_TREND_SMC` | `BTC/USDT` | **SHORT** | `TP3_RUNNER` | `+2.66R` | Rp+327,108 | Rp12,038,814 |
| `2026-11-21 06:00` | `V10_TREND_SMC` | `BTC/USDT` | **SHORT** | `TP1_TP2` | `+3.02R` | Rp+381,751 | Rp12,420,565 |
| `2026-11-21 13:00` | `V10_TREND_SMC` | `BTC/USDT` | **SHORT** | `SL` | `-1.02R` | Rp-133,024 | Rp12,287,541 |
| `2026-11-23 01:00` | `V10_TREND_SMC` | `XAU/USD` | **SHORT** | `TP3_RUNNER` | `+10.53R` | Rp+1,358,572 | Rp13,646,113 |
| `2026-11-25 17:00` | `V10_TREND_SMC` | `BTC/USDT` | **SHORT** | `BEP` | `+0.30R` | Rp+42,985 | Rp13,689,098 |
| `2026-11-25 18:00` | `V10_TREND_SMC` | `XAU/USD` | **SHORT** | `BEP` | `+0.31R` | Rp+44,558 | Rp13,733,656 |
| `2026-11-27 16:00` | `V10_TREND_SMC` | `BTC/USDT` | **SHORT** | `SL` | `-1.05R` | Rp-151,414 | Rp13,582,243 |
| `2026-11-29 13:00` | `V10_TREND_SMC` | `BTC/USDT` | **SHORT** | `BEP` | `+0.30R` | Rp+42,784 | Rp13,625,027 |
| `2026-12-01 02:00` | `V10_TREND_SMC` | `BTC/USDT` | **SHORT** | `SL` | `-1.05R` | Rp-150,216 | Rp13,474,811 |
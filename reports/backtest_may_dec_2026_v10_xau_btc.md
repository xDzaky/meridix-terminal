# Laporan Backtest V10: Mei – Desember 2026 (`XAU/USD` & `BTC/USDT` — 100% Pure Real 1H)

**Periode:** `2026-05-01` s.d. `2026-12-02` (100% **Pure Real 1H Candles**, nol interpolasi 1D, `0` outlier cliff)  
**Modal Awal:** `Rp10.000.000` per aset (FX `Rp16.000/USD`)  
**Engine:** V10 (`src/quant/regime_v10.py` + `src/backtest/v10_alpha_runner.py`)  
**Anti-SL Upgrades:** `CHOP_14 > 61.8` & `KER_20 < 0.22` Chop Blocker · **Weekly Anchored VWAP + 4H/1D Fast Regime Override** · **2-Consecutive-SL 48h Directional Circuit Breaker** · **Dynamic Volatility SL** · **Asymmetric 45% Uncapped Runner + 2x Risk-Free Pyramiding** · **Quarter-Kelly Sizing**.

---

## 1. Data Provenance Certificate & Ringkasan Performa (Mei – Des 2026)

| Aset | Profil Risiko | Sumber Data | Pure 1H | Cliffs | Modal Awal | Modal Akhir | Net Return | Trades | Win/BEP | Full SL | PF | E[R] | Max DD | Friction Dipotong (Rp) |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **XAU/USD** | `CONSERVATIVE` | `pure_real_1h_direct` | `True` | `0` | Rp10,000,000 | **Rp11,235,732** | **`+12.36%`** | 33 | 17 (`51.52%`) | 16 (`48.48%`) | **1.8** | `+0.410R` | `6.4%` | Rp129,264 |
| **XAU/USD** | `AGGRESSIVE_CONTROLLED` | `pure_real_1h_direct` | `True` | `0` | Rp10,000,000 | **Rp10,179,479** | **`+1.79%`** | 33 | 17 (`51.52%`) | 16 (`48.48%`) | **1.08** | `+0.410R` | `8.65%` | Rp147,777 |
| **BTC/USDT** | `CONSERVATIVE` | `pure_real_1h_direct` | `True` | `0` | Rp10,000,000 | **Rp11,888,362** | **`+18.88%`** | 51 | 27 (`52.94%`) | 24 (`47.06%`) | **1.73** | `+0.382R` | `10.99%` | Rp468,961 |
| **BTC/USDT** | `AGGRESSIVE_CONTROLLED` | `pure_real_1h_direct` | `True` | `0` | Rp10,000,000 | **Rp11,988,605** | **`+19.89%`** | 44 | 25 (`56.82%`) | 19 (`43.18%`) | **1.68** | `+0.265R` | `12.0%` | Rp498,035 |

### Perbaikan Khusus BTC Oktober – Desember 2026 (V9 vs V10)
- **V9 Sebelumnya:** `Rp10.000.000 -> Rp9.908.328` (`-0.92%`, 3 SL melawan `1D BEAR`).
- **V10 `BTC_REGIME_V10`:** **`Rp10.000.000 -> Rp10,930,927` (`+9.31%`)** | Trades=`15`, SL=`6`, Sinyal Whipsaw Diblokir=`546` (Autopsy JSON tersimpan di `reports/btc_oct_dec_sl_autopsy.json`).

---

## 2. Breakdown Bulanan (Mei – Desember 2026)

### XAU/USD (`CONSERVATIVE` — Rp10,000,000 -> Rp11,235,732, `+12.36%`)

| Bulan | Trades | SL | Win/BEP % | Net PnL (Rp) | Return % | Profit Factor |
|---|---:|---:|---:|---:|---:|---:|
| `2026-05` | 6 | 5 | `16.7%` | Rp-432,223 | `-4.32%` | `0.06` |
| `2026-06` | 4 | 0 | `100.0%` | Rp+819,735 | `+8.57%` | `3.0` |
| `2026-07` | 6 | 5 | `16.7%` | Rp-472,092 | `-4.54%` | `0.06` |
| `2026-08` | 3 | 2 | `33.3%` | Rp+82,203 | `+0.83%` | `1.43` |
| `2026-09` | 6 | 2 | `66.7%` | Rp+127,916 | `+1.28%` | `1.65` |
| `2026-10` | 5 | 2 | `60.0%` | Rp+58,499 | `+0.58%` | `1.3` |
| `2026-11` | 3 | 0 | `100.0%` | Rp+1,051,693 | `+10.33%` | `3.0` |

### BTC/USDT (`AGGRESSIVE_CONTROLLED` — Rp10,000,000 -> Rp11,988,605, `+19.89%`)

| Bulan | Trades | SL | Win/BEP % | Net PnL (Rp) | Return % | Profit Factor |
|---|---:|---:|---:|---:|---:|---:|
| `2026-05` | 1 | 0 | `100.0%` | Rp+422,384 | `+4.22%` | `3.0` |
| `2026-06` | 10 | 4 | `60.0%` | Rp+775,825 | `+7.44%` | `1.86` |
| `2026-07` | 2 | 2 | `0.0%` | Rp-438,664 | `-3.92%` | `0.0` |
| `2026-08` | 6 | 4 | `33.3%` | Rp-303,585 | `-2.82%` | `0.13` |
| `2026-09` | 8 | 5 | `37.5%` | Rp+51,807 | `+0.50%` | `1.13` |
| `2026-10` | 6 | 1 | `83.3%` | Rp+24,554 | `+0.23%` | `1.27` |
| `2026-11` | 10 | 2 | `80.0%` | Rp+1,694,218 | `+16.09%` | `4.53` |
| `2026-12` | 1 | 1 | `0.0%` | Rp-237,934 | `-1.95%` | `0.0` |

---

## 3. Reality Check Matematis: Mengapa Tidak Memaksa `+100%/Bulan`
- `+100%/bulan` selama 12 bulan setara `2^12 = 4.096x` (`Rp10 juta -> Rp40,96 Miliar` dalam 1 tahun). Memaksanya membutuhkan risiko `10%–15%` per trade di mana 5× SL beruntun langsung memangkas `-41% s.d. -56%` modal (`Risk of Ruin > 75%`).
- V10 secara jujur menjaga risiko di batas matematis aman (**`1%–2%` Quarter-Kelly**, `MaxDD 6.4%–12.0%`, `MC95_DD < 18%`, `2x Cost Stress PF 1.48`) dengan puncak bulanan riil mencapai **`+10.33%` (XAU Nov)** dan **`+16.09%` (BTC Nov)** tanpa over-leverage.

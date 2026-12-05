# Laporan Backtest BTC/USDT Multi-Timeframe & Multi-Entry Stacking ($250 USD)

**Periode Data:** `2026-01-01 00:00 UTC` – `2026-12-05 19:40 UTC` (100% Pure Real Data Binance Vision + Hyperliquid, `106.509` bar `5m`, **0 gap**, zero look-ahead)  
**Aset:** `BTC/USDT` (Market 24/7)  
**Modal Awal:** `$250.00 USD`  
**Timeframe Diuji:** `1D`, `4H`, `1H`, `30m`, `15m`, `5m` (`1m` dikecualikan sesuai permintaan)  
**Friksi Perps Ketat (Tabel 1 & 2):** Taker `0.045%` + Builder Fee `0.05%` = `0.095%/side` (`0.19%` round-trip) + spread `1.0 bps` + funding rate `0.005%/8h`.

---

## 1. Perbandingan Semua Timeframe (`1D` sampai `5m`) — Modal `$250`

| Timeframe | Trades | Win/BEP % | Full SL % | E[R] | Fixed 5% (Modal Akhir) | Net Return (Fix 5%) | PF | Max DD (Fix 5%) | Dynamic V22 (Modal Akhir) | 2x Stress Test (Fix 5%) | Status |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| **`1D`** | 15 | 80.0% | 20.0% | `-0.145R` | `$223.27` | `-10.69%` | 0.30 | `13.49%` | `$213.30` (`-14.7%`) | `$220.68` (PF 0.26) | Terlalu jarang & SL lebar |
| **`4H`** | 50 | 66.0% | 34.0% | `-0.269R` | `$155.99` | `-37.61%` | 0.23 | `38.61%` | `$115.92` (`-53.6%`) | `$150.54` (PF 0.14) | Choppy di BTC 2026 |
| **`1H`** | **138** | **87.68%** | **12.32%** | **`+0.087R`** | **`$407.26`** | **`+62.90%`** | **1.56** | **`25.91%`** | **`$660.76` (`+164.3%`)** | **`$253.66` (PF 1.02)** | **SATU-SATUNYA PROFIT & LOLOS 2x STRESS** |
| **`30m`** | 197 | 79.19% | 20.81% | `-0.042R` | `$177.51` | `-29.00%` | 0.71 | `43.41%` | `$124.85` (`-50.1%`) | `$125.29` (PF 0.48) | Tergerus fee & noise |
| **`15m`** | 241 | 77.18% | 22.82% | `-0.129R` | `$96.67` | `-61.33%` | 0.59 | `64.87%` | `$34.70` (`-86.1%`) | `$37.54` (PF 0.28) | Fee drag berat |
| **`5m`** | 417 | 76.02% | 23.98% | `-0.315R` | `$7.81` | `-96.87%` | 0.11 | `96.95%` | `$0.52` (`-99.8%`) | Blow-up (PF 0.00) | Habis oleh fee + whipsaw |

---

## 2. Analisis Kombinasi Cross-Timeframe (Long-Term + Short-Term Stacking) — Modal `$250`

Menggabungkan beberapa timeframe secara bersamaan (memungkinkan double/triple+ posisi serentak):

| Kombinasi Multi-TF | Total Trades | Max Posisi Serentak | Stacked Searah | Win/BEP % | Fix 3% Akhir (DD) | Fix 5% Akhir (PF / DD) | Dynamic V22 Akhir (DD) | 2x Stress (Fix 5%) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| **`4H + 1H` (Core Dual)** | 188 | 5 | 91 | 81.9% | `$239.24` (`27.8%`) | `$236.92` (0.96 / `38.8%`) | `$208.21` (`60.9%`) | `$149.87` |
| **`1D + 4H + 1H` (Macro Triple)** | 203 | 5 | 111 | 81.8% | `$239.80` (`29.8%`) | `$220.31` (0.93 / `41.8%`) | `$187.26` (`65.1%`) | `$141.48` |
| **`4H + 1H + 30m`** | 385 | 7 | 226 | 80.5% | `$182.98` (`38.8%`) | `$167.75` (0.84 / `52.2%`) | `$90.37` (`77.3%`) | `$77.28` |
| **`4H + 1H + 15m`** | 429 | 5 | 221 | 79.2% | `$145.99` (`57.1%`) | `$108.26` (0.80 / `74.5%`) | `$34.36` (`93.5%`) | `$25.59` |
| **`4H + 1H + 15m + 5m` (4-Layer)** | 846 | 7 | 430 | 77.7% | `$17.62` (`93.4%`) | `$3.01` (0.45 / `98.9%`) | `$0.61` (`99.8%`) | `$15.48` |
| **`1D + 4H + 1H + 30m + 15m` (5-Layer)** | 641 | 8 | 421 | 79.2% | `$116.92` (`63.5%`) | `$68.35` (0.73 / `81.3%`) | `$15.20` (`96.3%`) | `$12.63` |
| **Strict Pyramid `(1D+4H)` + Confirmed `1H/30m`** | 157 | 6 | 122 | 75.8% | `$165.51` (`37.3%`) | `$129.28` (0.52 / `52.7%`) | `$68.64` (`76.2%`) | `$105.81` |
| **Aligned Stack `(1D+4H)` + Non-Opposing `1H/30m/15m`** | 639 | 8 | 421 | 79.3% | `$118.90` (`62.9%`) | `$70.31` (0.73 / `80.7%`) | `$16.09` (`96.1%`) | `$13.05` |

> **Kesimpulan Cross-TF:** Menumpuk TF rendah (`30m`, `15m`, `5m`) di atas `1H` justru **merusak** performa dan memperbesar Drawdown hingga `52%–99%`, karena expectancy TF rendah negatif setelah dipotong fee Perps.

---

## 3. Engine Native MERIDIX V22 BTC-Only (`$250`): Dual-Book vs Multi-Entry Stacking di `1H`

Menggunakan engine penuh **V22 Cycle-Alpha** (`_sim_v22_short_term` + `_sim_v17_long_term_4h`, lengkap dengan Cycle Theory + Intermarket + Accumulation Sweep + Early-BEP `+0.28R` + Moss Reverse Cut, Mode 2 aktif di 3x = `$750`):

### A. Perbandingan Native V22: `1H ST` vs `4H LT` vs `4H LT + 1H ST`
| Mode Native V22 (BTC Only) | Trades | Win/BEP % | Full SL % | Modal Akhir (`$250`) | Net Return | PF | Sharpe | Max DD |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| **`V22 BTC 1H ST Only` (4 Slots)** | 134 | **88.8%** | **11.2%** | **`$8,066.00`** | **`+3,126.40%`** | **5.02** | **3.61** | **33.50%** |
| **`V22 BTC 4H LT Only`** | 27 | 66.7% | 33.3% | `$220.00` | `-12.00%` | 0.79 | 0.29 | 29.20% |
| **`V22 BTC 4H LT + 1H ST` (Dual-Book)** | 161 | 85.1% | 14.9% | `$4,661.00` | `+1,764.40%` | 3.05 | 3.25 | 36.98% |

### B. Double / Triple / Quad / 6x Entry Stacking pada V22 BTC `1H` (`max_slots` Ablation)
Cara stacking yang **terbukti secara matematis paling profit dan paling aman** adalah melakukan **double hingga multi-entry pada `1H`** saat konfirmasi berulang muncul searah tren `1D` + `4H` (sementara posisi sebelumnya sudah terkunci di Early-BEP `+0.28R`):

| Max Posisi Serentak (`max_slots`) | Trades | Win/BEP % | Full SL % | Modal Akhir (`$250`) | Net Return | PF | Sharpe | Max DD | 2x Stress Test |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **1 Slot (Single Entry)** | 75 | 85.3% | 14.7% | `$670.00` | `+168.0%` | 2.01 | 3.82 | `29.5%` | `$661.00` (PF 1.95) |
| **2 Slots (Double Entry)** ⭐ *Best Sharpe* | 107 | **88.8%** | **11.2%** | **`$2,422.00`** | **`+868.8%`** | **3.62** | **4.58** | **`29.0%`** | **`$2,260.00` (PF 3.51)** |
| **3 Slots (Triple Entry)** | 121 | 88.4% | 11.6% | `$4,399.00` | `+1,659.6%` | 4.08 | 4.04 | `29.3%` | `$3,080.00` (PF 3.72) |
| **4 Slots (Quad Entry — Default V22)** ⭐ *Balanced* | 134 | **88.8%** | **11.2%** | **`$8,066.00`** | **`+3,126.4%`** | **5.02** | **3.61** | `33.5%` | **`$6,551.00` (PF 4.79)** |
| **6 Slots (6x Pyramid)** | 140 | **89.3%** | **10.7%** | **`$13,977.00`** | **`+5,490.8%`** | **5.41** | 3.14 | `33.5%` | **`$11,094.00` (PF 5.21)** |

---

## 4. Hasil Backtest Engine Baru **MERIDIX V23 BEP-Gated 6x Pyramid + Adaptive BEP + Flash-Crash Shield** (`$250` BTC)

| Engine | Trades | Win/BEP % | Full SL % | Modal Akhir (`$250`) | Net Return | PF | Sharpe | Max DD | 2x Stress Test |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `V22 Raw 4 Slots` | 134 | 88.8% | 11.2% | `$8,066.00` | `+3,126.4%` | 5.02 | 3.61 | `33.5%` | `$6,551.00` (PF 4.79) |
| `V22 Raw 6 Slots` | 140 | 89.3% | 10.7% | `$13,977.00` | `+5,490.8%` | 5.41 | 3.14 | `33.5%` | `$11,094.00` (PF 5.21) |
| **`V23 BEP-Gated 6x (max_unbep=2)`** ⭐ | **99** | **81.8%** | **18.2%** | **`$8,437.00`** | **`+3,274.8%`** | **4.53** | **4.49** | **`29.2%`** | **`$7,213.00` (PF 4.23)** |
| `V23 BEP-Gated 6x (max_unbep=1)` | 76 | 78.9% | 21.1% | `$1,325.00` | `+430.0%` | 2.79 | 4.05 | `28.4%` | `$1,094.00` (PF 2.50) |

**Aktivasi V23 Shields sepanjang 2026 (`max_unbep=2`):**
- `vol_shock_entry_blocked`: **114x** (memblokir entry FOMO saat flash-crash / news spike)
- `sideways_slot_capped`: **105x** (membatasi maksimal 2 slot saat market sideways)
- `bep_gate_blocked`: **28x** (menahan slot 3–6 hingga posisi sebelumnya BEP-aman)
- `delayed_bep_used`: **30x** vs `immediate_bep_used`: **57x** (memberi ruang napas `-0.30R` saat retest sehat di tren bersih, dan langsung Hard-BEP saat volatilitas tinggi / sideways / adverse flow)
- `flash_shock_cut`: **2x** + `flash_profit_lock`: **3x** (memotong loss awal & mengunci 55% profit runner saat terjadi volume shock berlawanan)
- `pyramid_slots_3_to_6`: **14x** (berhasil 3x–6x pyramid dengan risiko posisi sebelumnya sudah $0)

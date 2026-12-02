# Laporan Backtest Detail Trade-by-Trade: Oktober – Desember 2026 (`XAU/USD` & `BTC/USDT`)

**Periode:** `2026-10-01` s.d. `2026-12-02` (100% **Pure Real 1H Candles**, nol interpolasi 1D)  
**Modal Awal:** `Rp10.000.000` (Risiko `1.0%` / trade, FX `Rp16.000/USD`)  
**Engine:** V9 `BALANCED_V8` (`src/backtest/v9_sniper_runner.py` + `src/quant/smc_ict_volume.py`)  
**Aturan Eksekusi:** Strict Worst-Case Intrabar SL-First Fill · Full Spread + Commission + Overnight Swap/Funding · Zero Look-Ahead Verified

---

## 1. Ringkasan Performa (Modal Awal `Rp10.000.000`)

| Aset | Sumber Data | Modal Awal | Modal Akhir | Net PnL (Rp) | Return | Trades | Win/BEP | Full SL | Profit Factor | E[R] | Max DD |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **XAU/USD** | Pure Real 1H (`GC=F`) | Rp10.000.000 | **Rp10.687.830** | **+Rp687.830** | **`+6.88%`** | 9 | 5 (`55.6%`) | 4 (`44.4%`) | **2.49** | **+0.653R** | **2.44%** |
| **BTC/USDT** | Pure Real 1H (`Binance+Gate`) | Rp10.000.000 | **Rp9.908.328** | **-Rp91.672** | **`-0.92%`** | 4 | 1 (`25.0%`) | 3 (`75.0%`) | 0.75 | -0.163R | **3.61%** |
| **Portofolio Gabungan** | Pure Real 1H | Rp20.000.000 | **Rp20.596.158** | **+Rp596.158** | **`+2.98%`** | 13 | 6 (`46.2%`) | 7 (`53.8%`) | **1.68** | **+0.402R** | **< 3.6%** |

---

## 2. Konsep Teknikal & Fundamental yang Dipakai (Selaras dengan 3 Gambar Referensi)

1. **Multi-Timeframe (MTF) Market Structure — `BOS` & `CHoCH` (Gambar 1 & 2):**
   - `1D` & `4H` (closed-bar, zero look-ahead) menentukan arah tren utama (`BULL` / `BEAR`).
   - `1H` mendeteksi **BOS (Break of Structure)** untuk kelanjutan tren dan **CHoCH (Change of Character)** untuk pergeseran struktur awal.
2. **SMC Supply/Demand, Order Block (`OB`), `FVG/VOG` & Inducement (`$$$`) (Gambar 1 & 2):**
   - **Order Block (`OB`) & Breaker Block:** Candlestick berlawanan terakhir sebelum impulsif displacement yang menembus struktur (area *BUY ZONE* / *SUPPLY AREA*).
   - **FVG / VOG (Fair Value Gap):** Celah ketidakseimbangan 3-candle yang sering dijemput kembali (*mitigation*) sebelum harga melanjutkan tren.
   - **Inducement (`$$$`) & Liquidity Sweep (`BSL/SSL`):** Mendeteksi penyapuan likuiditas ritel di atas swing high / di bawah swing low sebelum harga memantul dari OB/Supply.
3. **Volume Profile (`VPVR`) + Fibonacci Premium/Discount (`0.618–0.786 OTE`) + VSA/CVD (Gambar 3):**
   - **VPVR (`POC`, `VAH`, `VAL`):** Memetakan area *High Volume Node* (seperti grafik kiri Gambar 3) yang berhimpit dengan zona Supply/Demand.
   - **Premium & Discount Zone (`0% – 50% – 100%`):** Memastikan posisi searah zona nilai (tidak mengejar ekstrem overbought/oversold) dan memanfaatkan **VSA** (*Stopping Volume / Absorption*) serta **CVD** (*Cumulative Volume Delta*).
4. **Konfirmasi Candlestick, Killzone & Fundamental Makro PIT:**
   - Pola closed-bar (`PIN_BAR`, `ENGULFING_VOL`, `DISPLACEMENT_FVG`, `IB_BREAKOUT`), sesi likuiditas tinggi (**London Killzone `07:00–11:00 UTC`** & **London/NY Overlap `12:00–16:00 UTC`**), dan data makro Point-in-Time FRED (`DFII10` Real Yield, `DXY`, `US Net Liquidity`).
5. **Manajemen Risiko & Profit Berkala (`TP1 / TP2 / TP3 Runner` + True BEP) (Gambar 1):**
   - **SL Struktural:** Ditempatkan di luar area Supply/Demand (`OB` / `Protected Swing`) dengan buffer `ATR` agar tidak mudah tersapu wick.
   - **TP1 (`+1.4R` XAU / `+1.5R` BTC):** Ambil `25%–30%` profit → otomatis geser SL ke **True BEP** (`net_pnl >= 0` setelah fee/spread).
   - **TP2 (`+2.8R` XAU / `+3.0R` BTC):** Ambil `30%` profit → kunci SL di `+1.30R`.
   - **TP3 & Uncapped Runner (`+4.8R+`):** Sisakan runner dengan trailing `SuperTrend`/`Chandelier Exit` (seperti *TP3 High H4 → TP4* di Gambar 1).

---

## 3. Log Detail Setiap Trade — `XAU/USD` (Okt – Nov 2026, Pure Real 1H)

| # | Waktu Open → Close (UTC) | Side | Entry / SL | Target TP1 / TP2 / TP3 | Alasan Open Trade (Momentum & Teknikal) | Status Exit | R-Mult | PnL (Rp) | Saldo (Rp) |
|---:|---|---|---:|---|---|---|---:|---:|---:|
| **01** | `10-07 10:00` → `10-07 16:00` | **SHORT** | `4142.58` / `4171.45` | `4102.17` / `4061.76` / `4004.03` | `1D+4H+1H BEAR` · `OB/FVG` · `CVD Bearish` · **`PIN_BAR`** · London KZ · Macro `-0.535` | **BEP** (TP1 hit, MFE `+1.78R`) | `+0.39R` | `+Rp46.475` | `Rp10.046.475` |
| **02** | `10-08 07:00` → `10-09 01:00` | **SHORT** | `4143.88` / `4177.89` | `4096.27` / `4048.66` / `3980.64` | `1D+4H+1H BEAR` · `OB/FVG` · `CVD Bearish` · **`PIN_BAR`** · London KZ · Macro `-0.583` | **SL** (`SL_ADVERSE_REGIME`, MFE `+0.43R`) | `-1.03R` | `-Rp124.027` | `Rp9.922.448` |
| **03** | `10-12 11:00` → `10-13 04:00` | **SHORT** | `4192.18` / `4220.57` | `4152.42` / `4112.66` / `4055.87` | `1D+4H+1H BEAR` · **`VSA` + `CVD`** · Directional Close · London KZ · Macro `-0.634` | **SL** (`SL_ADVERSE_REGIME`, MFE `+0.65R`) | `-1.03R` | `-Rp123.092` | `Rp9.799.356` |
| **04** | `10-13 16:00` → `10-15 00:00` | **SHORT** | `4175.28` / `4198.53` | `4142.72` / `4110.16` / `4063.65` | `1D+4H+1H BEAR` · **`OB/FVG` + `VSA` + `CVD`** · London/NY Overlap · Macro `-0.603` | **TP1 + TP2** (MFE `+3.45R`) | **`+1.72R`** | **`+Rp202.530`** | `Rp10.001.886` |
| **05** | `10-15 12:00` → `10-20 09:00` | **LONG** | `4173.82` / `4131.42` | `4233.19` / `4292.55` / `4377.36` | `1H BULL` counter-HTF (`1D/4H BEAR`) · `OB/FVG` + `VSA` · London/NY Overlap | **SL** (`SL_PROFIT_GIVEBACK`, sempat `+1.10R`) | `-1.02R` | `-Rp122.756` | `Rp9.879.130` |
| **06** | `11-04 12:00` → `11-06 03:00` | **LONG** | `4054.81` / `4009.27` | `4118.56` / `4182.32` / `4273.40` | `1H BULL` pullback · `OB/FVG` + `CVD` · London/NY Overlap · Macro `+0.267` | **BEP** (TP1 hit, MFE `+2.22R`) | `+0.37R` | `+Rp44.134` | `Rp9.923.263` |
| **07** | `11-09 08:00` → `11-10 13:00` | **LONG** | `4104.11` / `4059.22` | `4166.96` / `4229.81` / `4319.60` | `4H+1H BULL` (`1D BEAR`) · `OB/FVG` + `CVD` · London KZ · Macro `+0.080` | **SL** (`SL_PROFIT_GIVEBACK`, sempat `+1.19R`) | `-1.03R` | `-Rp122.506` | `Rp9.800.757` |
| **08** | `11-11 14:00` → `11-23 01:00` | **SHORT** | `4021.90` / `4056.08` | `3974.04` / `3926.19` / `3857.82` | **`1D+4H+1H BEAR` · `CHOCH` · `OB/FVG` · `DISPLACEMENT_FVG` · `VSA+CVD`** · Overlap · Macro `-0.282` | **TP3 RUNNER** (MFE **`+15.18R`**, MAE `0.12R`) | **`+7.12R`** | **`+Rp838.012`** | **`Rp10.638.769`** |
| **09** | `11-25 09:00` → `11-25 17:00` | **SHORT** | `3557.06` / `3608.58` | `3484.92` / `3412.79` / `3309.75` | `1D+4H+1H BEAR` · `DISC/PREM` + `CVD` · London KZ · Macro `-0.639` | **BEP** (TP1 hit, MFE `+2.00R`) | `+0.38R` | `+Rp49.061` | **`Rp10.687.830`** |

---

## 4. Log Detail Setiap Trade — `BTC/USDT` (Okt – Des 2026, Pure Real 1H)

| # | Waktu Open → Close (UTC) | Side | Entry / SL | Target TP1 / TP2 / TP3 | Alasan Open Trade (Momentum & Teknikal) | Status Exit | R-Mult | PnL (Rp) | Saldo (Rp) |
|---:|---|---|---:|---|---|---|---:|---:|---:|
| **01** | `10-12 11:00` → `10-13 00:00` | **LONG** | `83,400.77` / `81,235.73` | `86,648` / `89,896` / `94,659` | `4H SuperTrend Flip` + `EMA200 4H` + `OB/FVG` + `CVD` (melawan `1D BEAR`, Macro `-0.353`) | **SL** (`SL_ADVERSE_REGIME`, MFE `0.00R`) | `-1.04R` | `-Rp134.254` | `Rp9.865.746` |
| **02** | `10-21 07:00` → `10-23 22:00` | **LONG** | `83,157.94` / `80,748.26` | `86,772` / `90,387` / `95,688` | `4H SuperTrend Flip` + **`IB_BREAKOUT`** + `VSA+CVD` di `DEEP_PREMIUM_OTE` (melawan `1D BEAR`) | **SL** (`SL_ADVERSE_REGIME`, MFE `+0.72R`) | `-1.06R` | `-Rp135.008` | `Rp9.730.738` |
| **03** | `11-04 23:00` → `11-05 15:00` | **LONG** | `80,510.53` / `76,928.41` | `85,884` / `91,257` / `99,138` | `4H SuperTrend Flip` + `OB/FVG` + `VSA+CVD` di `DEEP_PREMIUM_OTE` (melawan `1D/4H BEAR`, Macro `-0.378`) | **SL** (`SL_ADVERSE_REGIME`, MFE `+0.11R`) | `-1.02R` | `-Rp128.999` | `Rp9.601.739` |
| **04** | `11-05 23:00` → `11-15 02:00` | **SHORT** | `76,081.20` / `80,644.09` | `69,237` / `62,393` / `52,354` | **`1D+4H+1H BEAR` Searah 100%** · `4H SuperTrend Flip` + `EMA200 4H` + `CVD Bearish` · Macro `-0.292` | **TP1 + TP2** (MFE **`+3.08R`**, MAE `0.07R`) | **`+2.46R`** | **`+Rp306.589`** | **`Rp9.908.328`** |

---

## 5. Pelajaran Langsung dari SL Autopsy (Okt – Des 2026)
- **Mengapa `XAU/USD` Profit `+6.88%` (`PF 2.49`)?** Karena setiap setup yang **searah penuh `1D + 4H + 1H` + `OB/FVG` + `VSA/CVD` di Killzone** (terutama `#04` `+Rp202.530` dan `#08` `+Rp838.012`) menghasilkan payoff asimetris (`+1.72R` hingga `+7.12R`), sementara 2 dari 4 SL (`#05`, `#07`) sempat profit `+1.10R`–`+1.19R` sebelum berbalik (*SL_PROFIT_GIVEBACK*) karena melawan `1D BEAR`.
- **Mengapa `BTC/USDT` `-0.92%`?** Seluruh 3 SL (`#01, #02, #03`) terjadi karena **Long melawan tren `1D BEAR`** (dan 2 di antaranya masuk di zona `DEEP_PREMIUM_OTE`), sedangkan satu-satunya trade yang searah penuh `1D+4H+1H BEAR` (`#04`) langsung tembus `TP1 + TP2` (`+2.46R` / `+Rp306.589`, MAE hanya `0.07R`).

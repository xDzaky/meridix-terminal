# PRD & Quantitative Upgrade Blueprint v4: XAU/USD Profitability Overhaul, BTC/USD Alpha Upgrade & 24/7 Live-Demo Execution Parity

**Document Version:** 4.0\
**Target Repository:** `https://github.com/xDzaky/rt-market` (Referensi commit terbaru: `bcb0b7bfa749de2cb10d95011d93042ecd850398`)\
**Target Coding Agent:** **Gemini 4 Carbon**\
**Objectives:**

1. Mendiagnosa akar masalah mengapa **XAU/USD kurang profitable** dan membangun strategi khusus XAU berbasis mikrostruktur sesi & *liquidity sweep* (`XAUAlphaV2`).
2. Meningkatkan performa **BTC/USD** dari baik menjadi *institutional-grade* lewat filter *regime*, *Funding/OI/CVD divergence*, dan *volatility-scaled runner* (`BTCAlphaV2`).
3. Menjamin **100% paritas analisis & eksekusi** antara **Demo/Backtest** dengan **24/7 Live Trading Daemon** (termasuk *staged take profit* bertahap, *auto-BEP*, *crash recovery*, dan rekonsiliasi posisi broker/exchange).

*(Catatan Transparansi: Akses pembacaan langsung ke halaman diff GitHub masih dibatasi oleh kebijakan sistem di sesi ini, sehingga isi diff commit `bcb0b7bf` belum dapat dibaca baris per baris. Jika kamu ingin audit kode spesifik dari file tersebut, kamu bisa menempelkan potongan diff-nya di chat.)*

---

## 1. Diagnosa Kuantitatif: Mengapa XAU/USD Kurang Profitable Sementara BTC/USD Bagus?

Dalam praktik kuantitatif lintas aset, **kesalahan paling sering** adalah memakai arsitektur indikator dan bobot yang hampir sama untuk **Gold (`XAU/USD`)** dan **Bitcoin (`BTC/USD`)**. Keduanya memiliki mikrostruktur pasar yang sangat berbeda:

| Dimensi Mikrostruktur | BTC/USD (Crypto 24/7) | XAU/USD (Spot Gold / COMEX 24/5) | Penyebab XAU/USD Gagal pada Logic Generik |
| :--- | :--- | :--- | :--- |
| **Karakter Tren** | *Momentum-dominant* dengan *fat-tail breakout* panjang; indikator trend (EMA/SuperTrend/MACD) bekerja baik. | 60–70% waktu berupa konsolidasi + **Liquidity Sweep** (*stop-hunt*) sebelum bergerak searah tren asli. | Indikator lagging (EMA/SuperTrend) baru memicu entry **setelah** impuls hampir habis atau tepat di puncak *fakeout*. |
| **Struktur Sesi Waktu** | Likuiditas 24/7 relatif merata (sedikit puncak di sesi US). | Sangat terpolarisasi: **Asia (`00:00–06:30 UTC`)** = akumulasi/chop; **London (`07:00–10:30 UTC`)** & **NY Overlap (`12:30–16:30 UTC`)** = manipulasi & ekspansi. | Entry di sesi Asia sepi dan menjelang *daily rollover* (`20:30–22:30 UTC`) menghasilkan rentetan *whipsaw* + *spread* melebar. |
| **Perilaku Wick & SL** | Volatilitas tinggi tapi arah *breakout* cenderung lanjut jika volume/CVD mengonfirmasi. | Sangat sering mencetak *wick sweep* menembus *Previous Day High/Low (PDH/PDL)* atau *Asian Range* lalu langsung berbalik. | SL terlalu sempit (`1.2–1.5 × ATR` di `15m`) langsung tersapu *wick* sebelum harga bergerak ke target TP. |
| **Asimetri Makro** | Siklus *bull/bear* tajam dua arah (Long & Short sama-sama kuat). | Memiliki *structural secular drift* naik saat bank sentral akumulasi & *real yield* melandai. | Mengambil sinyal *short* melawan tren `1D/1W` emas tanpa konfluensi makro kuat menghasilkan *win rate* rendah. |

---

## 2. XAU/USD Profitability Overhaul: `XAUAlphaV2` (Decoupled Strategy Engine)

Pisahkan logika XAU/USD sepenuhnya dari BTC ke modul khusus `src/strategies/xau_alpha_v2.py`. Strategi ini menggabungkan riset mikrostruktur sesi emas ([FXNX Session Liquidity](https://fxnx.com/en/blog/master-xauusd-liquidity-sweep-strategies-stop-being-fuel); [Asian Liquidity Raid](https://medium.com/@market.muse/the-asian-liquidity-raid-strategy-for-xauusd-uncommon-but-proven-smc-setup-1ffab1420e0a); [ikeawesom/xauusd-backtest](https://github.com/ikeawesom/xauusd-backtest/blob/main/README.md)) dengan disiplin kuantitatif:

### 2.1 Hard Gate #1 — Strict Liquidity Session Killzone Filter

* **Allowed Entry Windows (UTC):**
  * **London Killzone:** `07:00 – 10:30 UTC`
  * **NY / London Overlap Killzone:** `12:30 – 16:30 UTC`
* **Hard Block Windows:** `00:00 – 06:59 UTC` (Asian Range Building — hanya dipakai untuk menghitung `AsianHigh` dan `AsianLow`) dan `16:31 – 23:59 UTC` (Late NY & *Rollover Spread Expansion*).
* **Dampak Ekspektasi:** Membuang mayoritas sinyal palsu berbiaya spread tinggi tanpa mengurangi peluang pergerakan besar harian emas.

### 2.2 Hard Gate #2 — Anti-Chasing VWAP Distance Filter

Emas sangat patuh pada **Session Anchored VWAP** (dimulai ulang setiap `00:00 UTC`). Jangan pernah mengejar entry ketika harga sudah terlalu jauh (*overextended*) dari nilai wajar intraday:

$$
d_{\text{VWAP}} = \frac{|C_t - \text{VWAP}_t|}{\text{ATR}_{14, \text{15m}}}
$$

* **Aturan:** Blokir entry breakout jika $d_{\text{VWAP}} > 1.6$. Zona entry optimal adalah $d_{\text{VWAP}} \in [0.0,\; 1.2]$.

### 2.3 Dual-Setup Alpha Khusus XAU/USD (Hanya Pilih 1 dari 2 Setup Berprobabilitas Tinggi)

#### Setup A — Session / PDH-PDL Liquidity Sweep + Structure Shift (`XAU_SWEEP`)

1. Hitung level likuiditas kunci: `AsianHigh`, `AsianLow` (`00:00–06:00 UTC`), serta `PDH` (Previous Day High) dan `PDL` (Previous Day Low).
2. **Deteksi Sweep Valid (pada bar tertutup `15m`):**
   * *Bearish Sweep (untuk Short):* $H_t > L_{\text{key}}$ **AND** $C_t < L_{\text{key}}$ (ekor menembus ke atas, tetapi body tutup kembali di bawah level) dengan rasio ekor atas $\frac{H_t - \max(O_t, C_t)}{H_t - L_t} \ge 0.40$.
   * *Bullish Sweep (untuk Long):* $L_t < L_{\text{key}}$ **AND** $C_t > L_{\text{key}}$ dengan rasio ekor bawah $\ge 0.40$.
3. **Konfirmasi Eksekusi:**
   * Terjadi **SMC `CHoCH` / `BOS`** searah pembalikan pada `5m` atau `15m`, **ATAU** bar berikutnya ditutup menembus *midpoint* bar *sweep* dengan volume relatif $\text{RVOL} \ge 1.2$.
   * **Macro Alignment:** Jika *counter-trend* terhadap `1D EMA 50/200`, wajib ada konfirmasi `DFII10` (Real Yield) atau `DXY` searah; jika tidak, **SKIP**!
4. **Stop-Loss & Target:**
   * `SL` = di balik puncak/lembah *sweep wick* + buffer $0.35 \cdot \text{ATR}_{14, \text{15m}}$ (minimal $1.6 \cdot \text{ATR}$).
   * `TP1` = sisi tengah *Asian Range* / `Session VWAP` ($\ge 1.0R$, tutup `40%` + geser ke **True BEP**).
   * `TP2` = sisi berlawanan *Asian Range* / `2.2R` (tutup `40%`).
   * `TP3` = *Trailing Stop* `SuperTrend(10, 3)` (sisa `20%`, *auto-flatten* maksimal `20:45 UTC` sebelum *rollover*).

#### Setup B — HTF Trend Pullback to VWAP / Keltner Midline (`XAU_PULLBACK`)

1. Aktif hanya saat pasar dalam rezim **Trending Bersih**: `1D` & `4H` searah (`Close > EMA50 > EMA200` untuk Long), $\text{ADX}_{14, \text{1H}} > 22$, dan `Keltner/Bollinger Squeeze` baru saja ekspansi.
2. Tunggu harga *pullback* menyentuh zona `Session VWAP` atau `EMA 20 (1H)` ($\text{RSI}_{14, \text{15m}}$ turun ke `40–48` saat uptrend, lalu berbalik naik dan *close* di atas `EMA 9`).
3. **Asymmetric Short Guard:** Untuk XAU/USD, batas skor masuk `LONG` = `+35`, sedangkan batas `SHORT` lebih ketat = `-50` (wajib konfirmasi `1D` bearish atau *bearish macro DFII10/DXY*) agar tidak melulu tergilas *secular bull drift* emas.

---

## 3. BTC/USD Alpha Upgrade: `BTCAlphaV2` (Dari Bagus ke Institutional-Grade)

Karena performa BTC/USD di sistemmu sudah cukup bagus, **jangan merombak fondasi trend-nya**—tambahkan 4 filter & *alpha enhancer* berbasis riset *perpetual futures* ([Fundamentals of Perpetual Futures](https://arxiv.org/html/2212.06888v7); [OctopusTakopi/funding-rate-alpha](https://github.com/OctopusTakopi/funding-rate-alpha); [SidShah2953/Perpetuals-Research](https://github.com/SidShah2953/Perpetuals-Research)):

### 3.1 Kaufman Efficiency Ratio (KER) Chop Filter (`src/quant/regime.py`)

Menghilangkan *drawdown* saat BTC bergerak *sideways* setelah reli besar:

$$
\text{KER}_{20}(t) = \frac{|C_t - C_{t-20}|}{\sum_{i=0}^{19} |C_{t-i} - C_{t-i-1}|} \in [0, 1]
$$

* $\text{KER}_{20} \ge 0.35$: **Clean Trend Regime** → aktifkan penuh sinyal *breakout* & *momentum* + alokasi *runner* `35%`.
* $0.20 \le \text{KER}_{20} < 0.35$: **Transitional Regime** → hanya terima sinyal dengan konfluensi `SMC + CVD`.
* $\text{KER}_{20} < 0.20$: **Chop / Sideways Regime** → **blokir seluruh sinyal breakout** (hanya izinkan *mean-reversion* di *Order Block* ekstrem atau *standby*).

### 3.2 Spot–Perp CVD Divergence & Funding Squeeze Multiplier

Memanfaatkan data `cryptofeed` (Spot Binance/Coinbase vs Perp Binance/Bybit):

1. **Funding Rate Z-Score (30-day rolling):** $z_{\text{FR}} = \frac{\text{FR}_t - \mu_{30d}}{\sigma_{30d}}$.
2. **OI-Price-CVD Matrix:**
   * **Short Squeeze Setup (Multiplier `1.25×` pada skor Long):** $C_t$ bertahan di atas support + $\Delta \text{CVD}_{\text{spot}} > 0$ + $z_{\text{FR}} < -1.0$ + $\Delta \text{OI} > 0$.
   * **Crowded Long Trap (Hard Block Long Baru):** $z_{\text{FR}} > +2.0$ **AND** $\Delta \text{OI} > +3\%$ (24h) **AND** $\Delta \text{CVD}_{\text{spot}} \le 0$ → blokir entry Long baru, dan jika sudah pegang posisi Long, langsung naikkan SL ke `+1.0R` atau tutup `50%` untuk menghindari *long liquidation cascade*.

### 3.3 Volatility-Targeted Position Sizing (Dynamic Risk Scaling)

BTC mengalami perubahan volatilitas ekstrem ($20\%$ s.d. $90\%$ *annualized*). Tambahkan skala volatilitas pada ukuran posisi agar kontribusi risiko stabil di semua rezim:

$$
w_{\text{vol}} = \text{clip}\left(\frac{\sigma_{\text{target}}}{\sigma_{\text{realized}, 14d}},\; 0.5,\; 1.25\right), \quad \text{RiskUSD}_{\text{adj}} = \text{RiskUSD}_{\text{base}} \cdot w_{\text{vol}}
$$

dengan $\sigma_{\text{target}} = 0.025$ (volatilitas harian target 2.5%).

### 3.4 Fat-Tail Runner Exit Upgrade (Chandelier Exit untuk BTC)

Ubah pembagian TP bertahap BTC agar menangkap reli multi-hari tanpa terpotong terlalu awal:

* **TP1 (`+1.2R`):** Tutup `30%`, geser SL ke **True BEP** (`entry ± (2 × taker_fee + 0.1 × ATR)`).
* **TP2 (`+2.5R`):** Tutup `35%`, geser SL sisa `35%` ke `+1.2R`.
* **TP3 Runner (`35%`):** Gunakan **Chandelier Exit** pada `1H`/`4H`:

  $$
  \text{CE}_{\text{long}, t} = \max_{i \in [t-21, t]}(H_i) - 3.0 \cdot \text{ATR}_{22, t}
  $$

  $$
  \text{CE}_{\text{short}, t} = \min_{i \in [t-21, t]}(L_i) + 3.0 \cdot \text{ATR}_{22, t}
  $$

---

## 4. Arsitektur 24/7 Live Execution Parity (Demo/Backtest == Real-Time Trader)

Agar sistem yang berjalan **24 jam non-stop pada data riil** menghasilkan keputusan analisis, entry, *partial take profit*, dan *BEP* yang **100% identik** dengan hasil **Demo/Backtest**, implementasikan pola **Single-Engine Hexagonal Architecture** (mengacu pada standar [NautilusTrader](https://github.com/nautechsystems/nautilus_trader) dan [QuantConnect Live Reconciliation](https://www.quantconnect.com/docs/v2/writing-algorithms/live-trading/reconciliation)):

### 4.1 Single Strategy Kernel (Zero Code Divergence)

Baik **Backtest**, **Demo/Paper**, maupun **24/7 Live Daemon** **WAJIB memanggil fungsi strategi yang sama persis**:

```python
# src/core/engine_interface.py
class ExecutionAdapter(Protocol):
    async def place_market_or_limit_entry(self, order: EntryOrder) -> FillResult: ...
    async def place_hard_stop_loss(self, position_id: str, sl_price: float, qty: float) -> str: ...
    async def place_reduce_only_tp(self, position_id: str, tp_price: float, qty: float) -> str: ...
    async def amend_stop_loss(self, order_id: str, new_sl: float, new_qty: float) -> str: ...
    async def get_open_positions_and_orders(self, asset: str) -> BrokerSnapshot: ...
```

* **Backtest Mode:** Memakai `HistoricalReplayClock` + `SimulatedBrokerAdapter` (menghitung *spread*, *slippage*, dan *worst-case intrabar fill*).
* **Demo / Paper Mode:** Memakai `LiveWebSocketClock` + `PaperBrokerAdapter` (menerima harga *bid/ask* live sungguhan, tetapi order disimulasikan di DB lokal).
* **24/7 Live Mode:** Memakai `LiveWebSocketClock` + `BinancePerpAdapter` (BTC) / `MT5OrOandaAdapter` (XAU).

### 4.2 Jaminan Kesamaan Analisis (Bar-Close & Warmup Determinism)

1. **Strict Closed-Candle Evaluation:** Live daemon **hanya** memanggil `strategy.on_bar_close(bar)` ketika exchange/feed mengirim flag `is_closed == True` (atau `T_close + 500ms` dengan verifikasi timestamp bar). Tidak ada evaluasi di tengah candle yang belum tutup.
2. **Identical Indicator Warmup Buffer:** Saat live daemon menyala, ia wajib menarik **300 bar historis terakhir** dari sumber kanonis yang sama sebelum memproses bar live pertama, sehingga nilai `EMA 200`, `SuperTrend`, `ATR 14`, dan `Session VWAP` identik hingga presisi floating-point dengan Demo/Backtest.
3. **Price Execution Basis:** Gunakan **`Bid` untuk exit Long / entry Short** dan **`Ask` untuk entry Long / exit Short** baik di Backtest (memakai *bid/ask* Dukascopy/Binance) maupun di Live agar *spread* tidak menciptakan ilusi profit di Demo.

### 4.3 Persistent Trade State Machine & Staged Take-Profit (Crash-Proof 24/7)

Semua posisi terbuka dan tahapan TP/BEP wajib disimpan di **PostgreSQL / SQLite (`live_positions` & `order_ledger`)**, bukan hanya di RAM Python:

1. **Saat Entry Terisi (`FILLED`):**
   * Segera kirim **Hard Stop-Loss (`STOP_MARKET` / `reduceOnly`)** ke server exchange/broker (sehingga jika VPS mati/internet putus, modal tetap terlindungi!).
   * Segera pasang **TP1 Limit (`reduceOnly`)** untuk `40%` (XAU) / `30%` (BTC) dan **TP2 Limit (`reduceOnly`)** untuk `40%` (XAU) / `35%` (BTC) langsung di order book exchange.
2. **Saat TP1 Terisi (Dideteksi via User Data WebSocket + Polling Backup 15 detik):**
   * State posisi di DB berubah: `OPEN_INITIAL` → `BEP_ARMED`.
   * Daemon otomatis membatalkan SL lama dan mengirim **SL baru di `P_BEP`** dengan `qty = remaining_qty` (menggunakan `client_order_id` idempoten agar tidak terjadi duplikasi order).
3. **Saat TP2 Terisi:**
   * State berubah: `BEP_ARMED` → `RUNNER_TRAILING`.
   * Pada setiap `on_bar_close`, daemon menghitung `SuperTrend` (XAU) atau `Chandelier Exit` (BTC); jika level *trailing* baru lebih menguntungkan daripada `current_sl`, daemon memanggil `amend_stop_loss()` secara otomatis.
4. **Startup & Reconnect Reconciliation Loop (Setiap 60 Detik & Saat Restart):**
   * Bandingkan `live_positions` di DB lokal vs `get_open_positions_and_orders()` di exchange/broker.
   * Jika posisi sudah tertutup di exchange saat daemon sempat offline (mis. kena SL/TP), perbarui DB lokal, hitung ulang PnL & *Daily Loss Limit*, lalu kirim laporan penutupan ke Telegram.
   * Jika ada posisi terbuka di exchange tanpa *hard SL* (anomali), daemon langsung memasang *emergency SL* dan mengirim alert kritis.

### 4.4 24/7 Operational Reliability Stack

* **Process Supervision:** Jalankan daemon via `Docker Compose (restart: unless-stopped)` atau `systemd` dengan *healthcheck* setiap 30 detik.
* **WebSocket Auto-Reconnect + Gap Backfill:** Jika WebSocket putus, lakukan *exponential backoff* (`1s → 2s → 4s → 30s`), lalu panggil REST API untuk mengisi *candle* yang terlewat sebelum melanjutkan *bar-close callback*.
* **Watchdog & Telegram Kill-Switch:**
  * Kirim *heartbeat* harian + alert instan jika tidak ada *tick* BTC $> 60$ detik atau *slippage* eksekusi $> 3\times$ normal.
  * Perintah Telegram: `/status` (posisi aktif, PnL harian, state TP/BEP), `/pause` (hentikan entry baru, tetap kelola posisi terbuka), `/flatten_all` (tutup darurat semua posisi).
* **Parity Audit Log (`parity_log`):** Setiap sinyal live mencatat *snapshot* input fitur (`OHLCV`, `VWAP`, `KER`, `CVD`, `Funding`, `Macro`) ke Parquet/DB sehingga di akhir minggu kamu bisa menjalankan **Replay Parity Test**—memutar ulang data live minggu tersebut di Backtest Engine dan memverifikasi bahwa **100% sinyal & aksi TP/BEP sama persis**!

---

## 5. Phased Implementation Roadmap (Untuk Gemini 4 Carbon)

### Sprint 1 — Decouple XAU & BTC Engines + Factor Ablation Test (Hari 1–3)

1. Pisahkan strategi menjadi `src/strategies/xau_alpha_v2.py` (`XAU_SWEEP` + `XAU_PULLBACK` + Killzone `07:00–10:30` & `12:30–16:30 UTC` + VWAP distance guard) dan `src/strategies/btc_alpha_v2.py` (`KER` chop filter + Spot-Perp CVD/Funding squeeze + Vol-Targeting + Chandelier Exit).
2. Jalankan *backtest* multi-tahun (`2020–2026`) pada data historis nyata (Dukascopy XAU/USD & Binance Vision BTC/USDT) dengan modal awal `Rp10.000.000` (`1%` risk) dan bandingkan metrik **Before vs After** per tahun.
3. **Acceptance Criteria:**
   * **XAU/USD OOS (Out-of-Sample):** `Profit Factor > 1.25`, `Expectancy > +0.15R`, `Max DD < 12%`, `OOS RankIC > +0.02`.
   * **BTC/USDT OOS:** Peningkatan *Sharpe Ratio* & penurunan *Max Drawdown* dibanding versi sebelumnya tanpa mengorbankan *net return*.

### Sprint 2 — Single Strategy Kernel & Persistent Position State Machine (Hari 4–6)

1. Refactor `BaseStrategy` & `ExecutionAdapter` agar Backtest, Demo/Paper, dan Live 24/7 menggunakan 100% kode analisis dan `PositionManager` yang sama.
2. Bangun tabel persisten `live_positions` & `order_ledger` (PostgreSQL/SQLite) untuk melacak tahapan `OPEN_INITIAL` → `BEP_ARMED` → `TP2_FILLED` → `RUNNER_TRAILING` beserta `client_order_id` idempoten.
3. **Acceptance Criteria:** Simulasi *kill process* (`SIGKILL`) di tengah posisi terbuka yang sudah mencapai TP1 → saat di-restart, daemon langsung merekonsiliasi state `BEP_ARMED` tanpa membuka order ganda atau kehilangan *stop-loss*.

### Sprint 3 — 24/7 Live Daemon, Broker Adapters & Reconciliation Watchdog (Hari 7–10)

1. Implementasikan `src/live/daemon.py` dengan *strict bar-close scheduler*, *300-bar warmup loader*, *WebSocket auto-reconnect + REST gap backfill*, dan *60-second broker reconciliation loop*.
2. Hubungkan `PaperBrokerAdapter` (menggunakan live *bid/ask* WebSocket) terlebih dahulu, lalu siapkan adaptor eksekusi nyata (Binance/Bybit Futures untuk BTC; MT5/OANDA untuk XAU) dengan flag default `EXECUTION_MODE=PAPER`.
3. Tambahkan perintah kontrol Telegram (`/status`, `/pause`, `/flatten_all`) dan *heartbeat watchdog*.

### Sprint 4 — 14-Day Live Paper Parity Verification (Hari 11–24)

1. Jalankan **24/7 Paper Daemon** selama 14 hari penuh sambil menyimpan seluruh *live bar* dan *decision snapshot* ke `parity_log`.
2. Di akhir hari ke-7 dan ke-14, jalankan `tests/test_live_demo_parity.py` untuk memutar ulang `parity_log` di Backtest Engine dan memverifikasi:
   * **Signal Match Rate = `100%`** (timestamp, arah, harga entry).
   * **Staged TP & BEP Trigger Match Rate = `100%`**.
   * **Execution Slippage Drift** antara Paper vs Real *Bid/Ask* berada dalam toleransi `< 0.10R`.
3. Hanya setelah 14 hari *parity test* lulus dan *live paper expectancy* positif, aktifkan modal riil bertahap (mulai risiko `0.5%` per trade).
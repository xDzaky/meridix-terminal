# Referensi API, Konfigurasi & Panduan Operasional

## 1. Variabel Environment (`.env`)

Salin `.env.example` menjadi `.env`. Jangan pernah menyimpan `.env` ke Git.

| Variabel | Wajib? | Fungsi |
| :--- | :---: | :--- |
| `TWELVEDATA_API_KEY` | Ya (untuk XAU live) | Menarik data OHLCV `XAU/USD` real-time (paket gratis mendukung hingga 8 req/menit). |
| `FRED_API_KEY` | Ya (untuk Makro live) | Menarik seri makro AS (`DFII10`, `DTWEXBGS`, `DFF`, `WALCL`, `WTREGEN`, `RRPONTSYD`, `T10YIE`) gratis dari St. Louis Fed. |
| `GEMINI_API_KEY` | Opsional | Mengaktifkan LLM Gemini untuk sintesis *Bull vs. Bear* (`AgentSynthesis`). Jika kosong, menggunakan debat deterministik lokal. |
| `TELEGRAM_BOT_TOKEN` & `TELEGRAM_CHAT_ID` | Opsional | Mengirim notifikasi sinyal aktif (`BUY`/`SELL`) otomatis ke chat/channel Telegram. |
| `CRYPTOQUANT_API_KEY` | Opsional | Menarik metrik *on-chain* exchange netflow BTC langsung dari CryptoQuant. |
| `REDIS_URL` | Opsional | Koneksi Redis 7 Streams (default fallback ke in-memory stream bila tidak aktif). |
| `DATABASE_URL` | Opsional | Koneksi TimescaleDB PostgreSQL 16 (default fallback ke SQLite `./data/rt_market.sqlite3`). |
| `DEFAULT_ACCOUNT_EQUITY_USD` / `DEFAULT_RISK_PCT` | Opsional | Modal default (`100000.0`) dan risiko per trade (`0.75%`, rentang `0.50–1.00%`). |

---

## 2. Daftar Endpoint FastAPI (`src/api/main.py`)

Dokumentasi Swagger interaktif otomatis tersedia di **`http://localhost:8000/docs`**.

| Method & Path | Deskripsi |
| :--- | :--- |
| `GET /health` & `GET /api/v1/health` | Status kesehatan API, mode eksekusi, serta backend bus (`redis`/`memory`) dan DB (`timescaledb`/`sqlite`). |
| `GET /api/v1/signals` | Mengembalikan objek `CompositeSignal` terbaru untuk kedua aset (`XAU/USD` & `BTC/USDT`). |
| `GET /api/v1/signals/latest?asset=XAU/USD` | Mengembalikan sinyal terakhir satu aset lengkap dengan `factors`, `risk_plan`, `agent_synthesis`, dan `source_timestamps`. |
| `GET /api/v1/signals/history?asset=XAU/USD&limit=20` | Riwayat log sinyal dari database. |
| `POST /api/v1/signals/evaluate` | Memicu evaluasi ulang secara *on-demand* dengan body JSON `{"timeframe":"1H","account_equity_usd":100000,"risk_pct":0.75,"force_blackout":false}`. |
| `GET /api/v1/market/bars?asset=XAU/USD&timeframe=1H&limit=120` | Mengembalikan bar OHLCV beserta overlay `ema_50`, `ema_200`, `supertrend`, `supertrend_dir`, dan `vwap`. |
| `GET /api/v1/context/macro-onchain` | Snapshot makro FRED, CFTC COT 52w, US Net Liquidity, BTC ETF Flows, MVRV, Funding Z-score, korelasi 30-hari XAU–BTC, bobot HRP, dan 95% CVaR. |
| `GET /api/v1/calendar/blackouts` | Daftar jadwal rilis makro `HIGH_IMPACT` 48 jam ke depan beserta status gerbang blackout aktif. |
| `GET /api/v1/news/recent?asset=XAU/USD&limit=8` | Daftar berita terbaru beserta probabilitas sentimen FinBERT. |
| `GET /api/v1/backtest/summary?timeframe=1H` | Ringkasan hasil *backtest* kausal (Sharpe, Sortino, Max Drawdown, Win Rate, Profit Factor, RankIC, ICIR). |
| `GET /api/v1/autopilot/status` | Status heartbeat terbaru loop AFK (`data/autopilot_status.json`), kredit TwelveData terpakai, posisi paper terbuka, dan ringkasan `PaperJournal`. |
| `WS /ws/signals` | Streaming WebSocket real-time: langsung mengirim `signal_snapshot` saat terhubung, meneruskan `signal_live` setiap kali sinyal baru terbit, dan mendukung perintah teks `"ping"` / `"refresh"`. |

---

## 3. Panduan Menjalankan & Operasional Harian

### Mode Lokal (Single Server)
```bash
npm --prefix dashboard run build
uvicorn src.api.main:app --host 0.0.0.0 --port 8000
```
Buka **`http://localhost:8000`** untuk mengakses dashboard.

### Mode Worker Terpisah
```bash
python3 -m src.api.worker
```
Worker akan memanfaatkan *freshness cache* di database sehingga aman dijalankan berdampingan dengan `uvicorn` tanpa menghabiskan kuota 8 req/menit TwelveData.

### Mode AFK / Unattended Paper-Trading (`src/api/autopilot.py`)
```bash
python3 -m src.api.autopilot --hours 5 --timeframe 15m --poll 45
```
* **Anti-Repainting (`completed_bar_only`):** Hanya mengevaluasi candle yang sudah tertutup penuh dan melewati batas bar + 20 detik jeda settle provider.
* **Hemat Kuota TwelveData (`src/core/ratelimit.py`):** Sliding-window `max_calls=7/60s`, batas harian `780` kredit, dan fetch inkremental (`limit=12` setelah riwayat terisi).
* **Firewall & Jurnal Nyata (`data/paper_journal.sqlite3`):** Memasok `daily_pnl_pct`, `trades_today`, dan `cooldown_min` riil ke `evaluate_risk_firewall`, mengelola posisi paper (`TP1 -> Breakeven`, `TP2`, trailing `SuperTrend`, time-stop 32 bar, dan XAU rollover flatten pukul `21:00 UTC`), serta menghasilkan laporan Markdown di `reports/autopilot_*.md` saat selesai.

### Mode Produksi (Docker Compose)
```bash
docker compose up -d --build
docker compose ps
```
Memulai 5 container terisolasi: `rt-market-redis`, `rt-market-timescaledb`, `rt-market-api`, `rt-market-worker`, dan `rt-market-dashboard`.

### Catatan Jaringan Bursa Kripto (Indonesia ISP)
Beberapa ISP lokal memblokir domain publik `binance.com`, `okx.com`, `bybit.com`, dan `kraken.com`. Jika terjadi blokir SSL/DNS, konektor BTC otomatis memakai fallback deterministik agar dashboard tidak pernah *crash*. Untuk feed BTC live tanpa VPN, gunakan VPS luar negeri atau konfigurasi proxy/VPN yang mengizinkan akses ke bursa kripto.

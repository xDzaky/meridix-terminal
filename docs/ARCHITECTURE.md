# Arsitektur Sistem — 6-Layer Event-Driven Pipeline

Dokumen ini menjelaskan desain arsitektur perangkat lunak, aliran data (*hot/warm/cold path*), skema penyimpanan, serta mekanisme *resilience* pada **XAU & BTC Real-Time Market Signal Intelligence Engine**.

---

## 1. Pemisahan Jalur Data (Hot / Warm / Cold Path)

| Jalur | Frekuensi | Modul | Tujuan |
| :--- | :--- | :--- | :--- |
| **Hot Path** | Sub-detik s.d. penutupan bar (`1m`, `15m`, `1H`) | `src/ingestion/btc_stream.py`, `src/ingestion/xau_stream.py`, `src/core/redis_bus.py` | Menjaga latensi rendah untuk harga OHLCV, *taker buy/sell volume* (CVD), dan distribusi sinyal live ke WebSocket `/ws/signals`. |
| **Warm Path** | 1m – 15m | `src/ingestion/btc_backfill.py`, `src/ingestion/news_calendar.py`, `src/quant/sentiment_finbert.py`, `src/quant/kronos_predictor.py` | Pembaruan *funding rate*, *open interest*, scraping headline RSS + skoring sentimen, serta inferensi Kronos secara asinkron (`asyncio.to_thread`) agar tidak memblokir *event loop*. |
| **Cold Path** | Harian / Mingguan | `src/ingestion/macro_fred.py`, `src/ingestion/cot_cftc.py`, `src/ingestion/onchain_btc.py` | Data makro FRED/ALFRED (*point-in-time*), posisi institusional CFTC COT mingguan, serta arus Spot BTC ETF & MVRV. |

---

## 2. Lapisan Infrastruktur & Fallback Deterministik

Sistem dirancang agar **100% siap produksi dengan Docker Compose** (Redis 7 + TimescaleDB PostgreSQL 16), namun tetap **dapat dijalankan langsung secara lokal tanpa layanan eksternal** melalui *transparent fallback*:

1. **Message Bus (`src/core/redis_bus.py`):**
   * Topik Redis Streams standar:
     * `stream:ohlcv:{asset}:{tf}` — Closed candle trigger
     * `stream:orderflow:{asset}` — Agregasi CVD, funding, dan OI
     * `stream:news:scored` — Headline yang telah dinilai FinBERT
     * `stream:signals:live` — Payload final `CompositeSignal` untuk WebSocket & Telegram
   * Jika `REDIS_URL` tidak dapat dijangkau dalam 1 detik, bus otomatis beralih ke *async in-memory stream* dengan kontrak pub-sub identik.
2. **Time-Series Store (`src/core/db.py` & `migrations/001_init_timescaledb.up.sql`):**
   * 5 tabel hypertable utama: `ohlcv_bars`, `macro_series`, `onchain_metrics`, `news_events`, dan `signals_log`.
   * **Anti-Duplikat:** Seluruh penyisipan candle memakai `ON CONFLICT (asset, timeframe, timestamp_utc) DO UPDATE` sehingga tidak pernah ada timestamp ganda.
   * **ALFRED Point-in-Time (`get_macro_series_pit`):** Setiap observasi makro menyimpan `vintage_date`, memastikan *backtest* hanya membaca nilai makro yang benar-benar sudah rilis pada tanggal tersebut (nol *revision look-ahead bias*).
   * Jika PostgreSQL/TimescaleDB tidak aktif, repositori otomatis beralih ke SQLite lokal (`SQLITE_FALLBACK_PATH`).
3. **Proteksi Rate-Limit & Anti-Overwrite (`src/api/engine_service.py`):**
   * Setiap timeframe memiliki *Freshness TTL* (`15m`: 15 menit, `1H`: 30 menit, `4H`: 2 jam, `1D`: 12 jam, `1W`: 24 jam).
   * Bila proses `uvicorn` dan `worker` berjalan bersamaan, data yang masih segar di DB tidak di-fetch ulang ke TwelveData (melindungi kuota gratis 8 req/menit).
   * Jika API eksternal mengembalikan `429 Too Many Requests` atau gangguan jaringan sementara, engine **tidak pernah menimpa candle live di DB** dengan data *fallback* sintetis.

---

## 3. Keamanan & Isolasi

* **Zero Secret Leak:** Logger `httpx` dan `httpcore` disetel ke `WARNING` di `src/api/main.py` dan `src/api/worker.py` agar `apikey` / `api_key` pada query string tidak pernah tercetak ke stdout/file log.
* **Parameterized SQL:** 100% query di `src/core/db.py` menggunakan parameter terikat (`$1..$N` untuk `asyncpg`, `?` untuk `sqlite3`).
* **Agent Sandbox (`src/agents/tools.py`):** Pembaca konfigurasi untuk agen memblokir pola `..`, `/`, `\` dan memverifikasi `Path.resolve().is_relative_to(CONFIG_DIR)` untuk mencegah celah *path traversal* (`CVE-2026-114106`).
* **HTTP Security Headers:** Middleware FastAPI menyertakan `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: strict-origin-when-cross-origin`, dan `X-RateLimit-Limit`.

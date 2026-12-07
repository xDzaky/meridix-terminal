# MERIDIX — Final Master Plan: 30-Day Live Demo Forward-Test & Production Real-Money Readiness (Desember 2026 → Januari 2027)

**Target Repositori:** `https://github.com/xDzaky/meridix-terminal` (Baseline: Commit `286dc4f`, `meridix-terminal-v24-final-full.zip`)  
**VPS Produksi:** Pakaicloud `meridix-api-01` (`31.58.103.59`, 2 vCPU, 2 GB RAM, 30 GB NVMe, Ubuntu 24.04 LTS)  
**Frontend Live:** `https://meridix.pages.dev/app`  
**Periode 30-Day Forward-Test Demo:** 7 Desember 2026 – 6 Januari 2027 (`PAPER_DEMO`, modal `$250.00`)  
**Target Publikasi Real Account:** Januari 2027 (`HYPERLIQUID_MAINNET` siap aktif lewat 1 toggle `.env`)  
**Target AI Coding Agent:** Gemini 4 Carbon

---

## 1. Status Baseline Terverifikasi & Tujuan Final

- **Backtest 1 Tahun Real-Data (`2025-12-07` → `2026-12-07`) Terverifikasi:**
  - Portofolio 4 Aset Inti (`BTC 1H` + `PAXG 4H` + `LINK 1H` + `DOGE 1H`) + **Smart Capital Engine**: **`$250.00 → $13,410.92 (+5,264.4%)`**, `178` trades (~15/bln), `83.7%` Win/BEP, `PF 3.22`, `Max DD 34.9%`.
  - **2x Stress Cost:** `$250.00 → $11,322.45` (`PF 2.92`). **Blind OOS (`Jul–Des 2026`):** `$250.00 → $2,747.96` (`+999.2%`, `PF 3.32`, `Max DD 24.5%`).
- **Tujuan Rencana Final Ini:**
  1. Menutup **3 celah terakhir di jalur Real Money** sekarang juga sehingga kode produksi sudah 100% mampu mengeksekusi order nyata ke **Hyperliquid Mainnet/Testnet** (dengan tetap terkunci aman di balik `MERIDIX_ENABLE_MAINNET_LIVE=0` selama 30 hari testing demo).
  2. Menjalankan **30-Day Live Demo Forward-Test (`PAPER_DEMO`)** secara stabil tanpa gangguan di VPS `31.58.103.59` lengkap dengan backup otomatis, notifikasi Telegram, dan perekaman *track record* publik untuk peluncuran Januari 2027.

---

## 2. Sprint 1 — Real Hyperliquid L1 Order Broadcaster (`src/meridix/hl_exchange_client.py` & `fanout_executor.py`)

Saat ini `src/meridix/fanout_executor.py` baru mendekripsi `_agent_key` dan mencatat posisi ke SQLite lokal tanpa mengirim order ke API Hyperliquid `/exchange`. Lengkapi agar eksekusi akun real benar-benar live:

### 2.1 Buat `src/meridix/hl_exchange_client.py`
1. **Endpoint Resmi:**
   - Mainnet: `https://api.hyperliquid.xyz/exchange` (info: `https://api.hyperliquid.xyz/info`)
   - Testnet: `https://api.hyperliquid-testnet.xyz/exchange` (info: `https://api.hyperliquid-testnet.xyz/info`)
2. **Fungsi Wajib (menggunakan `eth_account` + skema tanda tangan L1 Hyperliquid / `hyperliquid-python-sdk`):**
   - `set_isolated_leverage(agent_key, asset_index, leverage, is_cross=False, testnet=True)`: Wajib dipanggil sebelum entry agar margin 100% **Isolated** (bukan Cross).
   - `place_marketable_entry_with_builder(agent_key, asset_index, is_buy, size, limit_px, cloid, builder_address, builder_fee_tenths_bps, testnet=True)`:
     - Kirim order `limit: {"tif": "Ioc"}` dengan batas slippage `15–25 bps` dari harga mark + `cloid` idempoten + parameter `builder: {"b": "0xdefBde7C8Fbf4b48f940566Cb5fC262347Fa089F", "f": 100}` (Pro `0.10%` / Desk `0.05%`).
   - `place_trigger_sl_order(agent_key, asset_index, is_buy_close, size, trigger_px, cloid, testnet=True)`:
     - Pasang Hard Stop-Loss asli di sisi exchange (`reduceOnly: True`, `trigger: {"isMarket": True, "triggerPx": trigger_px, "tpsl": "sl"}`) tepat setelah fill entry agar akun user tetap terlindungi bahkan jika VPS mati mendadak!
   - `modify_or_replace_sl(agent_key, asset_index, old_oid, is_buy_close, remaining_size, new_sl_px, testnet=True)`:
     - Dipanggil otomatis saat posisi naik ke `OPEN_RETEST_BUFFER (-0.30R)`, `OPEN_BEP_SECURED (True BEP)`, `TP2 Floor (+1.00R)`, atau **Uncapped Chandelier Trailing**.
   - `close_partial_ioc(agent_key, asset_index, is_buy_close, partial_size, limit_px, cloid, builder_param, testnet=True)`:
     - Dipanggil otomatis untuk **TP1 18% (`+0.28R`)**, **TP2 30% (`+2.25R`)**, `FLASH_SHOCK_CUT`, dan `MOSS_REVERSE_CUT`.

### 2.2 Integrasikan ke `src/meridix/fanout_executor.py`
1. Tambahkan parameter `live_broadcast: bool = False` (default `True` saat `HYPERLIQUID_NETWORK in {"testnet", "mainnet"}` dan `MERIDIX_ENABLE_MAINNET_LIVE=1` untuk mainnet; `False` pada unit test offline).
2. Saat `live_broadcast=True`:
   - Jalankan `set_isolated_leverage(...)` → `place_marketable_entry_with_builder(...)` → verifikasi status `filled` / `resting` dari respons JSON Hyperliquid → segera pasang `place_trigger_sl_order(...)`.
   - Simpan `exchange_oid` dan `sl_oid` ke tabel `user_positions` agar `reconciler.py` dapat memantau fill & memindahkan SL on-chain secara akurat.
3. Pertahankan **isolasi error ketat (`try/except` per user)** agar kegagalan pada User A (mis. margin kurang) tidak pernah mengganggu eksekusi User B.

---

## 3. Sprint 2 — Sinkronisasi Whitelist Aset & Bridge Multi-Mode (`hl_perps_guards.py` & `autonomous_engine.py`)

### 3.1 Perluas Whitelist Aset di `src/meridix/hl_perps_guards.py`
Menutup konflik di mana `autonomous_engine.py` sudah menjalankan 4 aset inti + dynamic altcoins, sementara `hl_perps_guards.py` masih menolak selain `BTC` & `PAXG`:
- Ubah `ALLOWED_TRADING_ASSETS` menjadi:
  - `CORE_TRADING_ASSETS = frozenset({"BTC", "PAXG", "LINK", "DOGE"})`
  - `DYNAMIC_SUPER_TREND_ASSETS = frozenset({"ETH", "SOL", "HYPE", "BNB", "XRP", "SUI", "AVAX"})`
  - `ALLOWED_TRADING_ASSETS = CORE_TRADING_ASSETS | DYNAMIC_SUPER_TREND_ASSETS`
- Pertahankan blokir keras terhadap koin mikro/illiquid di luar 11 aset terverifikasi di atas (`BLOCKED_ASSET_WHITELIST`) untuk mencegah serangan *wash-trading*.

### 3.2 Upgrade Routing Bridge di `src/terminal/autonomous_engine.py`
- Ganti `_bridge_to_hyperliquid_testnet_if_enabled(...)` menjadi `_bridge_to_hyperliquid_if_enabled(...)`:
  - `PAPER_DEMO`: Eksekusi **hanya** di paper ledger (aktif penuh selama 30 hari ke depan).
  - `HYPERLIQUID_TESTNET`: Eksekusi paper ledger + broadcast ke subscriber Testnet.
  - `HYPERLIQUID_MAINNET`: Hanya diizinkan jika **`MERIDIX_ENABLE_MAINNET_LIVE=1`** di `.env` VPS; memanggil `dispatch_signal_fanout_async(..., live_broadcast=True)` ke semua subscriber aktif (Pro/Desk) yang sudah lolos 4 lampu hijau (`Subscription ACTIVE` + `ApproveAgent` + `ApproveBuilderFee` + `Balance >= $25`).

---

## 4. Sprint 3 — Pengamanan & Pemantauan 30-Day Demo Forward-Test (7 Des 2026 – 6 Jan 2027)

### 4.1 Jaga VPS `31.58.103.59` Tetap Stabil 24/7 (Zero Interruption)
1. **Jangan reset database paper demo** setelah saldo `$250` mulai berjalan; biarkan `PAPER_DEMO` mengumpulkan riwayat trade murni selama 30 hari penuh.
2. **Aktifkan Backup Harian Otomatis (`crontab -e` di VPS):**
   ```cron
   0 2 * * * sqlite3 /opt/meridix/data/meridix_terminal.sqlite3 ".backup '/opt/meridix/data/backup_term_$(date +\%F).sqlite3'" && find /opt/meridix/data -name 'backup_term_*.sqlite3' -mtime +35 -delete
   ```
3. **Notifikasi Telegram Real-Time:** Pastikan `TELEGRAM_BOT_TOKEN` dan `TELEGRAM_CHAT_ID` aktif di `/opt/meridix/.env` VPS agar setiap event `OPEN`, `TP1 18%`, `BEP SECURED`, `TP2 30%`, `CLOSED_SL`, dan ringkasan harian 00:00 UTC langsung masuk ke Telegram kamu.

### 4.2 Jadwal Evaluasi 4 Minggu (7 Des 2026 – 6 Jan 2027)

| Minggu | Periode | Fokus Pemantauan & Aksi |
| :--- | :--- | :--- |
| **Minggu 1** | 7 – 13 Des 2026 | Implementasi Sprint 1 & 2 (`hl_exchange_client.py`, whitelist 11 aset, Mainnet bridge), lulus seluruh `pytest` (termasuk mock Hyperliquid `/exchange`), deploy ke VPS sambil menjaga `MERIDIX_ENABLE_MAINNET_LIVE=0` (`PAPER_DEMO` tetap jalan). |
| **Minggu 2** | 14 – 20 Des 2026 | Audit stabilitas 24/7: uptime `>= 99.5%`, pemakaian RAM VPS `< 1.4 GB`, verifikasi kesesuaian entry 1H closed-bar, dan pastikan tidak ada error WebSocket / Redis. |
| **Minggu 3** | 21 – 27 Des 2026 | Audit akurasi **Smart Capital Engine** (perubahan ukuran posisi otomatis mengikuti `equity_usd`), uji end-to-end akun beta di **Hyperliquid Testnet** (termasuk real order placement & SL modification di testnet). |
| **Minggu 4 (Pre-Launch)** | 28 Des 2026 – 6 Jan 2027 | 1) Beli custom domain `.com` di Cloudflare Registrar + pasang **Cloudflare Tunnel (`cloudflared`)** & tutup port 80/443 VPS.<br>2) Isi minimal **`100 USDC`** di saldo Perps Mainnet wallet Builder `0xdefBde7C8Fbf4b48f940566Cb5fC262347Fa089F` (mode akun `standard`).<br>3) Aktifkan webhook pembayaran produksi (Stripe / Midtrans / USDC).<br>4) Uji **1 trade real nominal kecil (`$25–$50`)** di `HYPERLIQUID_MAINNET` untuk memverifikasi entry, SL exchange-native, dan masuknya Builder Fee on-chain.<br>5) Ekspor **30-Day Verified Track Record** ke Landing Page → **GO-LIVE PUBLIK JANUARI 2027!** |

---

## 5. Checklist Test Otomatis Wajib Sebelum Push & Deploy

Jalankan seluruh pengujian berikut setelah Sprint 1 & 2 selesai:
- `pytest -v tests/test_meridix_terminal.py tests/test_hl_perps_guards.py tests/test_redteam_security.py`
- Tambahkan `tests/test_hl_exchange_client.py` (memverifikasi payload EIP-712 `place_marketable_entry_with_builder` memuat `builder.b == 0xdefB...089F`, `builder.f == 100`, `reduceOnly: True` pada SL, serta memblokir broadcast Mainnet jika `MERIDIX_ENABLE_MAINNET_LIVE != "1"`).
- `python3 scripts/verify_terminal_v23_parity.py` (memastikan kurva Smart Capital tetap konsisten).
- `cd dashboard && npm run typecheck && npm run lint && npm test && npm run build`.
- Pastikan `.env` **tidak pernah** ter-commit ke repositori publik `https://github.com/xDzaky/meridix-terminal`.

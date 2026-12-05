# MERIDIX — Security Hardening, Audit Fix & 30-Day Real-Time Testing Plan

**Target Repository:** `https://github.com/xDzaky/rt-market` (Baseline: Commit `bc49329`, 5 Desember 2026)\
**Target AI Coding Agent:** Gemini 4 Carbon\
**Target Publikasi:** Januari 2027 (Didahului 30 Hari Real-Time Testnet Soak-Test: 5 Des 2026 – 4 Jan 2027)\
**Infrastruktur Produksi:** Pakaicloud VPS (`Standard` — 2 vCPU, 2 GB RAM, 30 GB NVMe, `JKT-CYBER`, Ubuntu 24.04 LTS) + Cloudflare Pages/Workers + Supabase PostgreSQL 17 + Hyperliquid Perps (`BTC` & `PAXG`)

---

## 1. Tujuan & Ringkasan Eksekutif

Dokumen ini adalah spesifikasi teknis lengkap untuk menutup seluruh celah keamanan, bug data real-time, dan kekurangan fitur yang ditemukan saat audit repositori `xDzaky/rt-market` (commit `bc49329`), sekaligus memandu deployment 24/7 ke VPS Pakaicloud agar sistem dapat mengumpulkan data eksekusi real-time selama 1 bulan penuh sebelum publikasi Januari 2027.

### Daftar Prioritas Perbaikan

| ID | Prioritas | Area | Masalah yang Ditemukan di Commit `bc49329` | Target Perbaikan |
| :--- | :--- | :--- | :--- | :--- |
| **FIX-01** | **P0 (Kritis)** | Backend Security & RBAC | `POST /api/v1/meridix/admin/kill-switch` tanpa verifikasi JWT/role; endpoint `/overview`, `/wallet/connect`, `/bot/config` menerima `user_id` bebas dengan default `"owner-super-admin"`. | Pasang verifikasi Supabase Auth JWT + RBAC guard (`SUPER_ADMIN` vs `TRADER_PRO`/`TRADER_FREE`), hapus `user_id` dari payload/query publik. |
| **FIX-02** | **P0 (Kritis)** | WebSocket & Real-Time | `/ws/signals` tanpa auth; command `"refresh"` hardcode `timeframe="1H"`; task yang di-`cancel()` di `asyncio.wait` tidak di-`await` (risiko memory leak 30 hari). | Verifikasi JWT opsional/terpisah untuk channel publik vs privat, hormati timeframe aktif klien, dan bersihkan task `asyncio` secara aman. |
| **FIX-03** | **P1 (Tinggi)** | User Dashboard (`PnL Calendar`) | `GET /api/v1/meridix/pnl-calendar` masih memanggil simulasi backtest `run_v21_dual_mode(end_date="2026-12-03")` hardcoded. | Ganti ke query SQLite/Supabase riil dari tabel `user_positions` (per `user_id` terautentikasi) dengan mode `testnet`/`mainnet`. |
| **FIX-04** | **P1 (Tinggi)** | Risk Guardrails & IP Shield | `/bot/config` mengizinkan `risk_per_trade_pct` sampai `18.0%` dan `max_leverage` `20x`; data internal strategi/admin harus terisolasi total di backend. | Terapkan clamp risiko aman (`0.25%–2.0%` default `1.0%`), batas leverage bertingkat per tier, dan sanitasi payload respons API non-admin. |
| **FIX-05** | **P1 (Tinggi)** | Hybrid Billing Webhook | Tabel `subscriptions` & `revenue_ledger` sudah ada, namun belum ada endpoint webhook pembayaran otomatis (Midtrans / Stripe / USDC). | Implementasikan endpoint webhook dengan verifikasi signature HMAC + idempotency key dan sinkronisasi status `subscriptions`. |
| **FIX-06** | **P1 (Tinggi)** | VPS 2 GB RAM & CORS | CORS di `src/api/main.py` perlu kunci origin produksi; VPS 2 GB RAM rawan OOM jika Docker + Python + Redis tanpa batas memori & swap. | Konfigurasi `CORS_ALLOWED_ORIGINS` dari `.env`, tambahkan 2 GB swapfile + `mem_limit` di `docker-compose.prod.yml`, dan healthcheck otomatis. |

---

## 2. Sprint 1 — Security Hardening, JWT Auth & RBAC (`P0 — Wajib Sebelum Deploy VPS`)

### 2.1 Buat Modul Autentikasi `src/api/auth.py`

Buat modul terpusat yang memverifikasi **Supabase Auth JWT** menggunakan `SUPABASE_JWT_SECRET` (HS256) atau JWKS endpoint proyek Supabase.

**Spesifikasi Wajib:**

1. Tambahkan dependency FastAPI:
   * `get_current_user(authorization: str = Header(...)) -> AuthUser`: Mem-parsing header `Bearer <token>`, memverifikasi signature + expiry (`exp`) + audience (`authenticated`), lalu mengambil `user_id` (`sub`), `email`, dan `role` dari tabel `user_profiles` (cached 60 detik di memory agar hemat kuota Supabase).
   * `require_super_admin(user: AuthUser = Depends(get_current_user)) -> AuthUser`: Wajib melempar HTTP `403 Forbidden` jika `user.role != "SUPER_ADMIN"` atau `user.id != os.getenv("OWNER_SUPER_ADMIN_UID")`.
   * `get_optional_user(...) -> Optional[AuthUser]`: Khusus untuk mode **Paper Demo** publik (`/app?mode=paper`) yang hanya boleh membaca data market/sinyal publik (read-only) tanpa bisa mengubah konfigurasi bot atau wallet siapa pun.
2. **Larangan Mutlak:**
   * Hapus seluruh parameter `user_id: str = Query("owner-super-admin")` dan `user_id` pada request body di `src/api/main.py`. Identitas user **hanya** boleh berasal dari JWT `user.id`.
   * Jangan pernah menaruh fallback `"owner-super-admin"` ketika `ENV=production` atau `ENV=staging`. Mode dev bypass hanya boleh aktif jika `MERIDIX_DEV_AUTH_BYPASS=true` **dan** `ENV=local`.

### 2.2 Proteksi Seluruh Endpoint di `src/api/main.py`

| Endpoint | Proteksi Baru | Aturan Data & Keamanan |
| :--- | :--- | :--- |
| `POST /api/v1/meridix/admin/kill-switch` | `Depends(require_super_admin)` | Tolak `401/403` untuk non-admin. Catat setiap perubahan status ke tabel `admin_audit_logs` (timestamp, admin UID, alasan, IP). |
| `GET /api/v1/meridix/admin/revenue` (baru/terpisah) | `Depends(require_super_admin)` | Pisahkan metrik total user, active bots, dan `Builder Fee Revenue` ke endpoint khusus admin. |
| `GET /api/v1/meridix/overview` | `Depends(get_current_user)` | Kembalikan **hanya** data milik `user.id`. Jika `user.role != "SUPER_ADMIN"`, hapus/strip seluruh field internal (`playbooks`, `weights`, `builder_revenue`, `total_registered_users`, nama strategi internal). |
| `POST /api/v1/meridix/wallet/connect` | `Depends(get_current_user)` | Wajib verifikasi signature **EIP-712 / personal_sign** (`eth_account.Account.recover_message`) terhadap nonce sekali pakai sebelum menyimpan alamat wallet EVM & mengenkripsi `ApproveAgent` key via `crypto_vault.py` (AES-256-GCM). |
| `POST /api/v1/meridix/bot/config` | `Depends(get_current_user)` | Hanya boleh mengubah konfigurasi bot milik `user.id`. Cek `billing_guard.check_execution_entitlement(user.id)` sebelum mengizinkan `enabled=True` pada jaringan `mainnet`. |
| `GET /api/v1/meridix/pnl-calendar` | `Depends(get_current_user)` | Hanya mengembalikan kalender PnL milik `user.id` (atau agregat publik anonim jika diakses lewat `/api/v1/public/track-record`). |

### 2.3 Hardening Frontend Admin & RBAC (`dashboard/src/app.ts`)

1. Jangan menampilkan tombol sidebar `nav-tab-admin` (`Admin Kill-Switch`) sama sekali kecuali respons `GET /api/v1/meridix/me` mengembalikan `role === "SUPER_ADMIN"`.
2. Jika user non-admin mengetik URL `/app/admin` secara manual, redirect otomatis ke `/app` dengan notifikasi toast netral.
3. Kirim header `Authorization: Bearer <supabase_access_token>` pada setiap panggilan `fetch('/api/v1/meridix/...')` dan tangani respons `401 Unauthorized` dengan refresh token Supabase atau redirect ke `/login`.

---

## 3. Sprint 2 — Real-Time WebSocket, PnL Calendar & Risk Guardrails (`P1`)

### 3.1 Perbaikan WebSocket `/ws/signals` di `src/api/main.py`

Perbaiki 3 masalah spesifik pada handler WebSocket:

1. **Hormati Timeframe Aktif Klien:**
   * Terima pesan JSON terstruktur dari klien, misalnya: `{"action": "refresh", "timeframe": "15m", "symbol": "BTCUSDT"}` atau `{"action": "subscribe", "timeframe": "30m"}`.
   * Validasi `timeframe` terhadap whitelist `{"1m", "5m", "15m", "30m", "1H", "4H"}` (default `"30m"` jika tidak valid), lalu panggil `engine.evaluate_all_assets(timeframe=active_tf)` — **jangan** hardcode `"1H"`.
2. **Bersihkan `asyncio.wait` Tanpa Task Leak:**
   * Saat membatalkan pending tasks di loop WebSocket:

     ```python
     for task in pending:
         task.cancel()
     await asyncio.gather(*pending, return_exceptions=True)
     ```
   * Pastikan blok `finally:` selalu melakukan `unsubscribe` dari `engine.bus` agar memori tidak bocor selama koneksi aktif 30 hari.
3. **Rate Limit & Auth Token pada WebSocket:**
   * Terima token lewat query param `?token=<jwt>` atau pesan handshake pertama `{"action": "auth", "token": "<jwt>"}`.
   * Izinkan stream sinyal publik (harga live + bias umum) untuk Paper Demo dengan batas koneksi per IP (mis. maks 5 koneksi konkuren per IP), sementara event eksekusi pribadi (`order_filled`, `position_updated`) hanya dikirim ke socket yang terautentikasi sesuai `user_id`.

### 3.2 Migrasi `GET /api/v1/meridix/pnl-calendar` ke Data Real-Time

Hapus pemanggilan hardcoded `run_v21_dual_mode(..., end_date="2026-12-03")` di `src/api/main.py` (baris 563–578). Ganti dengan logika berikut:

1. Terima parameter query `year: int`, `month: int`, dan `network: Literal["testnet", "mainnet", "paper"] = "testnet"`.
2. Query tabel `user_positions` (di `platform_store.py` / SQLite WAL yang disinkronkan ke Supabase) untuk semua posisi berstatus `CLOSED` milik `user.id` pada bulan tersebut:
   * Kelompokkan berdasarkan tanggal UTC (`DATE(closed_at)`).
   * Hitung per hari: `net_pnl_usd` (termasuk dikurangi `accumulated_funding_usd` dan trading/builder fee), `trade_count`, `win_count`, `loss_count`, dan `return_pct`.
3. Sediakan pula endpoint publik terpisah `GET /api/v1/public/track-record?days=30` yang mengekspor ringkasan performa agregat **30-Day Live Testnet/Paper Forward-Test** (tanpa membocorkan nama strategi internal maupun detail akun pribadi) untuk ditampilkan di Landing Page pada saat rilis Januari 2027.

### 3.3 Batas Risiko & Leverage Aman di `POST /api/v1/meridix/bot/config`

| Parameter | Nilai Lama (Berbahaya) | Nilai Baru (Wajib) |
| :--- | :--- | :--- |
| `risk_per_trade_pct` | `0.25% – 18.0%` (default UI `5.0%`) | Default **`1.0%`**, batas aman **`0.25% – 2.0%`** (maks `3.0%` hanya untuk tier `DESK` dengan checkbox konfirmasi risiko eksplisit). |
| `max_leverage` | `1x – 20x` | Default **`3x`**, batas `TRADER_PRO`: **`1x – 5x`**, batas `DESK`: **`1x – 10x`**. |
| `strategy_mode` | Menampilkan nama internal (`V21 Dual-Mode 2027...`) | Tampilkan label produk bersih di UI & API (`Meridix Balanced 24/7`, `Meridix Precision`, `Meridix Conservative`). |

---

## 4. Sprint 3 — Hybrid Monetization Webhook (`Subscription + Builder Fee`)

Agar model pendapatan Hybrid siap menerima pembayaran riil saat rilis Januari 2027:

1. **Tambahkan `src/api/billing_webhooks.py`:**
   * `POST /api/v1/webhooks/stripe` (untuk kartu kredit/debit global — verifikasi header `Stripe-Signature`).
   * `POST /api/v1/webhooks/midtrans` (opsional untuk user Indonesia — verifikasi SHA-512 `signature_key`).
   * `POST /api/v1/webhooks/crypto` (untuk pembayaran USDC via NOWPayments/Coinbase Commerce/on-chain watcher — verifikasi HMAC).
2. **Alur Pembaruan Database (Idempoten):**
   * Simpan `event_id` webhook agar event duplikat tidak diproses dua kali.
   * Saat event `payment_succeeded` / `subscription_active` masuk:
     * Update tabel `subscriptions`: `status = 'ACTIVE'`, `tier = 'PRO' | 'DESK'`, `provider = 'STRIPE' | 'MIDTRANS' | 'CRYPTO_USDC'`, `current_period_end`.
     * Insert baris baru ke `revenue_ledger` dengan `source_type = 'SUBSCRIPTION'`.
   * Saat event `subscription_canceled` / `past_due` masuk:
     * Set `status = 'EXPIRED'`, biarkan posisi terbuka tetap dikawal SL/TP oleh `reconciler.py`, tetapi hentikan pembukaan posisi baru melalui `billing_guard.py`.
3. **Verifikasi Builder Fee On-Chain:**
   * Pastikan setiap order Hyperliquid tetap melampirkan builder address `0xdefBde7C8Fbf4b48f940566Cb5fC262347Fa089F` dengan `f = 50` (`0.05%` / 5 bps) dan pastikan `reconciler.py` mencatat estimasi + realisasi builder fee ke `revenue_ledger` (`source_type = 'BUILDER_FEE'`).

---

## 5. Sprint 4 — Deployment VPS Pakaicloud & Cloudflare Pages (30-Day Soak-Test)

### 5.1 Konfigurasi VPS Pakaicloud (`2 vCPU / 2 GB RAM / 30 GB NVMe`)

Karena RAM VPS 2 GB bersifat ketat untuk menjalankan FastAPI + Worker 60 detik + Reconciler + Caddy + SQLite/Redis, wajib jalankan optimasi berikut di `infra/deploy-pakaicloud.sh` dan `infra/docker-compose.prod.yml`:

1. **Aktifkan 2 GB Swapfile di Ubuntu 24.04 LTS:**

   ```bash
   sudo fallocate -l 2G /swapfile
   sudo chmod 600 /swapfile
   sudo mkswap /swapfile
   sudo swapon /swapfile
   echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
   sudo sysctl vm.swappiness=10
   ```
2. **Batas Memori Container di `infra/docker-compose.prod.yml`:**
   * `meridix-api` (Uvicorn `--workers 1` agar event bus & cache konsisten dan hemat RAM): `mem_limit: 900m`
   * `meridix-worker` (60s loop + reconciler + data recorder): `mem_limit: 512m`
   * `redis` (jika dipakai untuk event bus): `mem_limit: 128m` (`--maxmemory 96mb --maxmemory-policy allkeys-lru`)
   * `caddy` (Reverse proxy + auto HTTPS): `mem_limit: 128m`
3. **Firewall UFW & SSH Hardening:**
   * Buka **hanya** port `22` (SSH key-only), `80` (HTTP redirect), dan `443` (HTTPS/WSS). Tutup port `8000` (FastAPI) dan `6379` (Redis) dari publik — akses API hanya lewat Caddy.
4. **CORS & Environment Variables Produksi (`.env`):**

   ```env
   ENV=staging
   HYPERLIQUID_NETWORK=testnet
   EXECUTION_MODE=TESTNET
   CORS_ALLOWED_ORIGINS=https://meridix.pages.dev,https://meridix.com,https://www.meridix.com
   MERIDIX_DEV_AUTH_BYPASS=false
   ```

### 5.2 Konfigurasi Frontend di Cloudflare Pages

1. Hubungkan repositori GitHub `xDzaky/rt-market` ke **Cloudflare Pages** (atau deploy via Wrangler dari folder `dashboard/`).
2. Set build command & output directory sesuai `dashboard/package.json` (`npm run build` -> output `dashboard/dist` atau `dashboard/public`).
3. Set environment variable `API_ORIGIN` di Cloudflare Pages/Workers mengarah ke URL HTTPS backend Pakaicloud (misalnya `https://api.meridix.com` saat domain sudah aktif, atau via Cloudflare Tunnel `cloudflared` selama fase testing tanpa domain berbayar agar tetap HTTPS tanpa error *mixed content*).
4. Pastikan `_redirects` atau `dashboard/worker.js` memetakan:
   * `/` -> `landing.html`
   * `/app` dan `/app/*` -> `index.html`
   * `/api/*` dan `/ws/*` -> proxy ke `API_ORIGIN`

---

## 6. Suite Testing Otomatis & Jadwal Soak-Test 30 Hari (5 Des 2026 – 4 Jan 2027)

### 6.1 Automated Test Suite (Wajib Lulus di CI/Lokal Sebelum Deploy)

Buat atau lengkapi file pengujian di `tests/`:

1. **`tests/test_security_rbac.py`:**
   * Request tanpa token ke `/api/v1/meridix/admin/kill-switch` -> wajib `401`.
   * Request dengan JWT `TRADER_FREE` / `TRADER_PRO` ke `/api/v1/meridix/admin/kill-switch` -> wajib `403`.
   * Request dengan JWT `TRADER_PRO` ke `/api/v1/meridix/overview` -> wajib tidak mengandung key internal (`playbooks`, `weights`, `builder_revenue`).
   * Request `/bot/config` dengan `risk_per_trade_pct=15.0` -> wajib `422 Unprocessable Entity`.
2. **`tests/test_websocket_stability.py`:**
   * Koneksi ke `/ws/signals`, kirim `{"action": "refresh", "timeframe": "15m"}` -> pastikan payload balasan ber-timeframe `15m` (bukan `1H`).
   * Buka dan tutup 50 koneksi WebSocket beruntun -> pastikan tidak ada warning `Task exception was never retrieved` dan jumlah subscriber `engine.bus` kembali ke `0`.
3. **`tests/test_pnl_calendar_live.py`:**
   * Insert 3 posisi `CLOSED` dummy ke SQLite test DB untuk User A dan 1 posisi untuk User B -> pastikan `GET /api/v1/meridix/pnl-calendar` sebagai User A hanya menghitung 3 posisi milik User A dengan angka PnL + funding yang akurat.
4. **`tests/test_billing_webhooks.py`:**
   * Kirim payload webhook dengan signature salah -> wajib `400/401`.
   * Kirim payload webhook valid 2 kali (duplicate event ID) -> pastikan `revenue_ledger` hanya bertambah 1 baris (idempoten).

### 6.2 Jadwal Operasional 30 Hari Menuju Publikasi Januari 2027

| Fase | Rentang Tanggal | Fokus & Kriteria Lulus (Exit Criteria) |
| :--- | :--- | :--- |
| **Minggu 1: Hardening & Deploy** | 5 – 12 Des 2026 | Selesaikan `FIX-01` s/d `FIX-06`, lulus semua `pytest` + `dashboard/tests/`, aktifkan VPS Pakaicloud + Cloudflare Pages (`*.pages.dev`), mulai perekaman data real-time 24/7 di Hyperliquid Testnet. |
| **Minggu 2: Soak-Test Stabilitas** | 13 – 19 Des 2026 | Uptime server >= 99.5%, pemakaian RAM stabil di bawah 1.5 GB (tidak menyentuh OOM), nol banner `FEED: STALE` palsu, sinkronisasi SQLite WAL -> Supabase berjalan tanpa error `429`. |
| **Minggu 3: Audit Data & User Flow** | 20 – 26 Des 2026 | Verifikasi kesesuaian PnL Calendar terhadap riwayat fill Hyperliquid Testnet (`reconciler.py`), uji alur lengkap 2 akun tes (`TRADER_FREE` & `TRADER_PRO`), pastikan isolasi data dan proteksi IP strategi 100% bersih. |
| **Minggu 4: Domain, Billing & Go-Live** | 27 Des 2026 – 4 Jan 2027 | Beli domain `.com` di Cloudflare Registrar, sambungkan DNS ke Cloudflare Pages & Caddy (`api.meridix.com`), aktifkan webhook pembayaran produksi, uji 1–2 eksekusi nominal kecil di `HYPERLIQUID_MAINNET`, lalu publikasikan track record 30 hari di Landing Page. |

---

## 7. Checklist Akhir Sebelum Publikasi ke User Global

* \[ \] Seluruh endpoint admin mengembalikan `403` untuk akun non-admin dan tercatat di audit log.
* \[ \] Zero leak: tidak ada nama strategi internal, bobot playbook, atau alamat wallet user lain yang muncul di respons Network tab browser user biasa.
* \[ \] Custom domain berbayar (`.com`) aktif dengan SSL penuh di frontend (Cloudflare Pages) dan backend (`api.<domain>` via Caddy).
* \[ \] Data real-time 30 hari terekam rapi tanpa gap panjang dan tampil akurat di PnL Calendar & metrik publik.
* \[ \] Emergency Kill-Switch diuji langsung (menekan tombol Halt benar-benar menghentikan eksekusi worker dalam < 5 detik dan mengirim alert Telegram).
* \[ \] Backup harian otomatis file SQLite WAL (`data/meridix_platform.sqlite3`) aktif melalui cron job di VPS Pakaicloud.
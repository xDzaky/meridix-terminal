# MERIDIX — End-to-End AI Agent Execution Runbook (Audit Fix, GitHub Backup, VPS SSH Deploy & Cloudflare Pages)

**Target AI Coding Agent:** Gemini 4 Carbon\
**Workspace Lokal:** `~/Desktop/rt-market`\
**Referensi Plan Utama:** `docs/meridix-audit-fix-and-30day-testing-plan.md`\
**Repositori GitHub:** `https://github.com/xDzaky/rt-market` (branch `main`)\
**Target VPS Produksi (Pakaicloud):** `meridix-api-01` — `root@31.58.103.59` (Ubuntu 24.04 LTS, 2 vCPU, 2 GB RAM, 30 GB NVMe, `JKT-CYBER`)\
**Target Frontend:** Cloudflare Pages (Free domain `https://<project-name>.pages.dev`)\
**Mode Operasi 30 Hari Pertama (5 Des 2026 – 4 Jan 2027):** `HYPERLIQUID_NETWORK=testnet` & `EXECUTION_MODE=TESTNET`

---

## Aturan Keamanan Wajib Sebelum Eksekusi

1. **Dilarang keras** menuliskan password SSH, API key, `SUPABASE_SERVICE_ROLE_KEY`, atau private key di file kode, skrip, `README`, atau commit Git.
2. Segera pasang **SSH Key (`ed25519`)** saat login pertama ke VPS `31.58.103.59`, lalu ganti password `root` awal dan matikan login SSH berbasis password setelah akses SSH key terverifikasi.
3. Jangan pernah melakukan `git add .` secara membabi buta. Pastikan `.env`, `*.sqlite3`, `*.db`, dan file kunci lokal masuk `.gitignore` sebelum push ke GitHub.

---

## Fase 1 — Implementasi Penuh `docs/meridix-audit-fix-and-30day-testing-plan.md`

Buka dan baca seluruh isi `docs/meridix-audit-fix-and-30day-testing-plan.md`, lalu kerjakan secara berurutan di workspace lokal `~/Desktop/rt-market`:

### 1.1 Security Hardening & RBAC (`FIX-01`)

1. Buat `src/api/auth.py` untuk verifikasi Supabase Auth JWT (`get_current_user`, `require_super_admin`, `get_optional_user`).
2. Pasang `Depends(require_super_admin)` pada `POST /api/v1/meridix/admin/kill-switch` dan pisahkan metrik revenue admin ke endpoint khusus admin.
3. Hapus parameter `user_id` bebas dan default `"owner-super-admin"` di `src/api/main.py` untuk `/overview`, `/wallet/connect`, `/bot/config`, dan `/pnl-calendar`. Gunakan `user.id` dari JWT terverifikasi.
4. Pada `POST /api/v1/meridix/wallet/connect`, pastikan verifikasi signature EIP-712 / `personal_sign` aktif sebelum menyimpan alamat wallet dan mengenkripsi agent key via `crypto_vault.py`.
5. Di `dashboard/src/app.ts`, sembunyikan tab `nav-tab-admin` untuk role non-`SUPER_ADMIN`, kirim header `Authorization: Bearer <token>` di semua request API, dan pastikan respons `/overview` non-admin tidak membocorkan nama strategi internal maupun bobot playbook.

### 1.2 WebSocket Real-Time, Live PnL Calendar & Risk Clamp (`FIX-02`, `FIX-03`, `FIX-04`)

1. Perbaiki `@app.websocket("/ws/signals")` di `src/api/main.py`:
   * Terima `timeframe` aktif dari pesan klien (`{"action": "refresh", "timeframe": "15m"}`) dan validasi terhadap whitelist `{"1m", "5m", "15m", "30m", "1H", "4H"}` (hapus hardcode `"1H"`).
   * Pastikan semua task yang di-`cancel()` pada `asyncio.wait` di-`await` dengan `await asyncio.gather(*pending, return_exceptions=True)` dan `unsubscribe` di blok `finally:`.
2. Ganti implementasi `GET /api/v1/meridix/pnl-calendar` agar menarik posisi `CLOSED` riil milik `user.id` dari `platform_store` / `user_positions` (hapus hardcode `run_v21_dual_mode(..., end_date="2026-12-03")`).
3. Tambahkan endpoint publik `GET /api/v1/public/track-record?days=30` (agregat anonim tanpa bocoran IP strategi).
4. Perketat validasi `/api/v1/meridix/bot/config`: default `risk_per_trade_pct = 1.0%` dengan batas aman `0.25%–2.0%` (maks `3.0%` khusus tier `DESK`) dan `max_leverage` `1x–5x` (`10x` untuk `DESK`).

### 1.3 Hybrid Billing Webhook & Persiapan Docker Produksi (`FIX-05`, `FIX-06`)

1. Buat `src/api/billing_webhooks.py` (endpoint webhook Stripe/Midtrans/Crypto USDC dengan verifikasi signature HMAC dan idempotency key) yang memperbarui tabel `subscriptions` dan `revenue_ledger`.
2. Perbarui konfigurasi CORS di `src/api/main.py` agar membaca `CORS_ALLOWED_ORIGINS` dari `.env` (mendukung `https://*.pages.dev` untuk tahap testing).
3. Sesuaikan `infra/docker-compose.prod.yml` untuk VPS **2 GB RAM**:
   * `meridix-api` (`uvicorn --workers 1`): `mem_limit: 900m`
   * `meridix-worker`: `mem_limit: 512m`
   * `redis` (jika aktif): `mem_limit: 128m` (`--maxmemory 96mb --maxmemory-policy allkeys-lru`)
   * `caddy`: `mem_limit: 128m`

### 1.4 Verifikasi Test Lokal (Wajib Hijau Sebelum Lanjut ke Fase 2)

Jalankan seluruh suite test:

```bash
pytest -q tests/
cd dashboard && npm test && npm run build
```

Pastikan seluruh tes baru (`test_security_rbac.py`, `test_websocket_stability.py`, `test_pnl_calendar_live.py`, `test_billing_webhooks.py`) dan build frontend lulus tanpa error.

---

## Fase 2 — Backup & Push Bersih ke GitHub (`xDzaky/rt-market`)

1. Cek status file dan pastikan tidak ada secret atau database lokal yang ikut ter-stage:

   ```bash
   git status
   git diff --stat
   ```
2. Verifikasi `.gitignore` mencakup `.env`, `.env.*` (kecuali `.env.example`), `data/*.sqlite3*`, dan `*.pem`/`*.key`.
3. Commit dan push ke branch `main`:

   ```bash
   git add -A
   git commit -m "feat(security,realtime,deploy): implement audit fixes FIX-01..06, RBAC, live PnL calendar & 2GB VPS config"
   git push origin main
   ```
4. Verifikasi commit terakhir sudah muncul di remote `origin/main` sebelum masuk ke VPS.

---

## Fase 3 — Login SSH ke VPS Pakaicloud (`31.58.103.59`) & Deploy Backend 24/7

### 3.1 Setup SSH Key (Tanpa Menyimpan Password di Kode)

Dari laptop lokal:

```bash
# Buat SSH key jika belum ada
test -f ~/.ssh/id_ed25519 || ssh-keygen -t ed25519 -C "meridix-deploy" -f ~/.ssh/id_ed25519 -N ""

# Salin public key ke VPS (masukkan password awal secara interaktif saat diminta)
ssh-copy-id -i ~/.ssh/id_ed25519.pub root@31.58.103.59

# Tes login tanpa password
ssh -i ~/.ssh/id_ed25519 root@31.58.103.59 "uname -a && docker --version && docker compose version"
```

### 3.2 Hardening VPS, 2 GB Swapfile & Firewall UFW

Jalankan di dalam VPS (`ssh root@31.58.103.59`):

```bash
# 1. Aktifkan 2 GB Swapfile agar VPS 2 GB RAM aman dari OOM
if [ ! -f /swapfile ]; then
  fallocate -l 2G /swapfile
  chmod 600 /swapfile
  mkswap /swapfile
  swapon /swapfile
  echo '/swapfile none swap sw 0 0' >> /etc/fstab
  sysctl -w vm.swappiness=10
  echo 'vm.swappiness=10' >> /etc/sysctl.conf
fi

# 2. Firewall UFW (hanya port 22, 80, 443)
ufw allow 22/tcp
ufw allow 80/tcp
ufw allow 443/tcp
ufw --force enable

# 3. Verifikasi Docker & Git terpasang
apt-get update -y && apt-get install -y git curl sqlite3
```

*(Setelah login SSH key dipastikan berhasil, jalankan `passwd root` untuk mengganti password awal dan set `PasswordAuthentication no` di `/etc/ssh/sshd_config` lalu `systemctl reload ssh`.)*

### 3.3 Clone Repo dari GitHub & Siapkan `.env` Produksi (Mode Testnet 30 Hari)

```bash
mkdir -p /opt/meridix
cd /opt/meridix
if [ ! -d .git ]; then
  git clone https://github.com/xDzaky/rt-market.git .
else
  git pull origin main
fi
```

Buat file `/opt/meridix/.env` dari `.env.example` (isi secret Supabase, Telegram, dan Hyperliquid Testnet secara aman di VPS):

```env
ENV=staging
HYPERLIQUID_NETWORK=testnet
EXECUTION_MODE=TESTNET
MERIDIX_DEV_AUTH_BYPASS=false
CORS_ALLOWED_ORIGINS=https://meridix.pages.dev,https://*.meridix.pages.dev
BUILDER_WALLET_ADDRESS=0xdefBde7C8Fbf4b48f940566Cb5fC262347Fa089F
BUILDER_FEE_TENTHS_BPS=50
```

### 3.4 Solusi Free HTTPS/WSS Tanpa Beli Domain Dulu (`sslip.io` + Caddy)

Karena frontend berjalan di HTTPS (`https://meridix.pages.dev`), browser **akan memblokir** panggilan API/WebSocket ke `http://31.58.103.59:8000` (*mixed content*). Untuk mendapatkan sertifikat SSL/TLS gratis yang stabil selama 30 hari testing tanpa membeli domain dulu:

1. Gunakan hostname wildcard gratis **`31-58-103-59.sslip.io`** yang otomatis mengarah ke `31.58.103.59`.
2. Konfigurasikan `infra/Caddyfile` di VPS:

   ```caddyfile
   31-58-103-59.sslip.io {
       reverse_proxy meridix-api:8000
   }
   ```
3. Jalankan stack produksi via Docker Compose:

   ```bash
   cd /opt/meridix
   docker compose -f infra/docker-compose.prod.yml up -d --build
   docker compose -f infra/docker-compose.prod.yml ps
   ```
4. Pasang backup harian otomatis SQLite WAL lewat `crontab -e`:

   ```cron
   0 2 * * * sqlite3 /opt/meridix/data/meridix_platform.sqlite3 ".backup '/opt/meridix/data/backup_$(date +\%F).sqlite3'" && find /opt/meridix/data -name 'backup_*.sqlite3' -mtime +14 -delete
   ```
5. Uji endpoint HTTPS backend dari lokal:

   ```bash
   curl -fsS https://31-58-103-59.sslip.io/health
   ```

---

## Fase 4 — Deploy Frontend ke Cloudflare Pages (Domain Gratis `*.pages.dev`)

Jalankan dari folder `~/Desktop/rt-market/dashboard` di laptop lokal:

### 4.1 Cek & Install Wrangler CLI

```bash
if ! command -v wrangler >/dev/null 2>&1; then
  npm install -g wrangler
fi
wrangler --version
wrangler whoami || wrangler login
```

### 4.2 Siapkan Routing Proxy `/api/*` & `/ws/*` untuk Cloudflare Pages

Periksa arsitektur `dashboard/` saat ini:

* Jika memakai **Cloudflare Pages** dengan output statis (`dashboard/dist` atau `dashboard/public`):
  1. Pastikan file `dashboard/worker.js` diadaptasi menjadi `_worker.js` di dalam folder output build (Pages Advanced Mode) atau gunakan Pages Functions di `dashboard/functions/` agar rute `/`, `/app/*`, `/api/*`, dan `/ws/*` berjalan mulus di `*.pages.dev`.
  2. Build frontend:

     ```bash
     cd ~/Desktop/rt-market/dashboard
     npm install
     npm run build
     ```
  3. Buat proyek Cloudflare Pages (jika belum ada) dan deploy:

     ```bash
     wrangler pages project create meridix --production-branch main || true
     wrangler pages deploy dist --project-name meridix --branch main
     ```

     *(Sesuaikan `dist` dengan folder hasil `build.mjs` di `dashboard/package.json`.)*
  4. Set environment variable `API_ORIGIN` di dashboard Cloudflare Pages (`Settings -> Environment variables -> Production`):
     * `API_ORIGIN` = `https://31-58-103-59.sslip.io` Lalu trigger re-deploy satu kali agar `API_ORIGIN` aktif di runtime `_worker.js`.
* Setelah deploy selesai, catat URL gratis yang diberikan Cloudflare: **`https://meridix.pages.dev`** (atau `<project-name>.pages.dev`).

---

## Fase 5 — Smoke Test End-to-End (Wajib Dilaporkan Agent Setelah Selesai)

Setelah Fase 1–4 selesai, AI agent wajib menjalankan pemeriksaan berikut dan melaporkan hasilnya:

| No | Pengujian | Perintah / Target | Kriteria Lulus |
| :--- | :--- | :--- | :--- |
| 1 | **GitHub Backup** | `git log -1 --oneline` & `git status` | Working tree bersih, semua perubahan sudah di-push ke `origin/main`, nol secret di git. |
| 2 | **Backend HTTPS & Health** | `curl -fsS https://31-58-103-59.sslip.io/health` | HTTP `200 OK`, SSL valid. |
| 3 | **RBAC Kill-Switch Guard** | `curl -i -X POST https://31-58-103-59.sslip.io/api/v1/meridix/admin/kill-switch` | Wajib HTTP `401` (tanpa token) dan `403` (token user biasa). |
| 4 | **Cloudflare Pages Live** | Buka `https://meridix.pages.dev/` dan `/app` | Landing page tampil di `/`, dashboard SPA tampil di `/app`, tidak ada error `mixed content` atau CORS di Console. |
| 5 | **WebSocket & Worker 24/7** | Cek log `docker compose logs --tail=50 meridix-worker` | Loop 60 detik berjalan normal, data real-time `BTCUSDT` & `XAUUSD` terekam, pemakaian RAM VPS `< 1.5 GB` (`free -h`). |
# MERIDIX — Master Setup & Implementation Blueprint (Local Testing → Pakaicloud Production)

**Brand Name:** **MERIDIX** *(Global Non-Custodial 24/7 Quantitative Trading Bot Platform)*\
**Core Repository:** `https://github.com/xDzaky/rt-market`\
**Target AI Coding Agent:** **Gemini 4 Carbon**\
**Phase 1 (Sekarang):** **Local Laptop Testing** (`HYPERLIQUID_NETWORK=testnet`, `$0` cost, Docker Compose + Supabase Free + Frontend Local/Vercel)\
**Phase 2 (Bulan Depan):** **Production Live 24/7** di **Pakaicloud `Standard (TURBO)`** (`2 vCPU · 2 GB RAM · 30 GB NVMe · 1 Dedicated IPv4 · JKT-CYBER · Ubuntu 24.04 LTS · Docker & Compose · Meridix Prod Engine / meridix-api-01`)

---

## 1. Ringkasan Seluruh Keputusan Final yang Sudah Dikunci

| Dimensi | Keputusan Final yang Dikunci |
| :--- | :--- |
| **Brand & Target Pasar** | **Meridix** — Platform SaaS bot trading *non-custodial* untuk pasar global (bukan hanya Indonesia). |
| **Venue Eksekusi (Jalur #1)** | **Single-Venue Hyperliquid Perpetual Futures** untuk kedua aset: **`BTC/USDT` → `BTC` Perp** dan **`XAU/USD` → `PAXG` Perp** (emas fisik 1:1 terregulasi Paxos). |
| **Model Wallet (Non-Custodial)** | **Beda User = Beda Wallet.** User menghubungkan MetaMask/Rabby pribadi, lalu menandatangani **`ApproveAgent`** (*trade-only*, tanpa izin *withdraw*) dan **`ApproveBuilderFee`**. |
| **Model Pendapatan (HYBRID)** | **1. Fixed Monthly Subscription** (`$15–$29/bln` atau `Rp149rb–Rp299rb/bln` untuk menutup server & dana cadangan) **+ 2. Hyperliquid Builder Fee** (`0.03%–0.05%` per trade, otomatis *on-chain*). |
| **Builder Fee Wallet (Public)** | `0xdefBde7C8Fbf4b48f940566Cb5fC262347Fa089F` *(Arbitrum Sepolia / Hyperliquid EVM — hanya alamat publik yang ditaruh di `.env`, private key TIDAK PERNAH di server)*. |
| **Core Quant Engine** | `rt-market` V12: Top-Down MTF SMC/ICT + Volume Profile + VSA + `CHOP_14`/`KER_20` + Bob Loukas 60-Day Cycle Theory + Multi-Exchange Large Limit Order Walls (`>= $2M`) + Intermarket (`SP500`, `DXY`, `DFII10`, `F&G`) + `BTCAlphaV2` (tanpa Sweep Recovery). |
| **Data & Sentimen MVP (`$0`)** | Binance/Hyperliquid Public WS, Deribit Options, Mempool, FRED API (cached 12h), CFTC COT, ForexFactory JSON, Alternative.me F&G, dan **`vaderSentiment` + Loughran-McDonald Financial Lexicon** (`< 20 MB RAM`, tanpa PyTorch berat). |
| **Database & Auth** | **Supabase** (PostgreSQL 16 + Auth Email/SIWE + *Row-Level Security* via `001_meridix_rls.sql`). |
| **Frontend & UI/UX** | **Next.js 15 + Tailwind + `wagmi`/`RainbowKit` + TradingView Lightweight Charts** bergaya *dark charcoal `#13151B` + mint neon `#10E598`* (deploy ke **Vercel**). |

---

## 2. Arsitektur Role (RBAC) & Sistem Monetisasi HYBRID

### 2.1 Tiga Role Platform

1. **`SUPER_ADMIN` (Pemilik Platform):** Akses `/admin` untuk **Global Kill-Switch** (pause semua bot), pantau status *heartbeat*, kelola *subscription* user, promosi strategi (`Champion / Challenger`), dan lihat total pendapatan *Subscription* + *Builder Fee*. Tidak pernah memiliki akses *withdraw* ke dana user.
2. **`TRADER_PRO` (Subscriber Aktif):** Akses penuh 24/7 *auto-trade* non-custodial untuk `BTC` & `PAXG (XAU)`, atur *risk %* (`0.5%–2.0%`), *leverage cap*, mode strategi (`V12_SNIPER` / `V10_TREND_SMC`), *Trade Evidence Dossier*, dan notifikasi Telegram pribadi.
3. **`TRADER_FREE` (Funnel Medsos / Demo):** Register/login, akses Dashboard live price, **Paper/Demo Simulator** (saldo virtual `$625` / `Rp10 jt`), Backtest Lab, dan *signal preview* tanpa *live execution*.

### 2.2 Logika Hybrid Billing Gate (`services/api/billing_guard.py`)

Bot eksekusi untuk `user_id` **HANYA boleh mengeksekusi order** jika **kedua syarat** terpenuhi:

1. **Subscription Entitlement Valid:** `subscriptions.status == 'ACTIVE'` **AND** `subscriptions.current_period_end > NOW()` (pada *Local Testnet*, sediakan endpoint/tombol admin `POST /admin/grant-pro` untuk uji coba tanpa payment gateway; saat produksi di Pakaicloud, hubungkan *webhook* **Midtrans/Xendit** untuk IDR dan **Stripe / USDC on-chain** untuk USD global).
2. **On-Chain Builder Fee Approved:** `user_wallet_connections.builder_fee_approved == True` dan setiap order melampirkan:

   ```python
   builder_param = {
       "b": os.environ["MERIDIX_BUILDER_ADDRESS"],  # 0xdefBde7C8Fbf4b48f940566Cb5fC262347Fa089F
       "f": 50,  # 50 tenths of a bps = 0.05% (maksimal protokol perps: 100 = 0.10%)
   }
   ```

---

## 3. Arsitektur Backend: 1 Centralized Signal Engine → Isolated Fan-Out Workers

Dirancang agar berjalan ringan (`< 1.1 GB RAM`) di laptop lokal maupun VPS Pakaicloud `2 GB RAM`:

1. **Centralized Signal Engine (`services/engine/` — 1 Proses Tunggal):**
   * Menghitung seluruh indikator V12 sekali saja per *closed candle*, menerbitkan objek `MasterSignal` + `TradeEvidenceDossier` ke Redis Stream `meridix:signals:live` dan menyimpannya ke tabel `master_signals` di Supabase.
2. **Isolated Fan-Out Executor (`services/executor/` — Per-User Queue):**
   * Membaca sinyal dari Redis Stream, lalu menaruh *job* terpisah per `user_id` aktif agar error pada 1 user (saldo kurang / API limit) tidak pernah mengganggu user lain.
   * Menggunakan **`cloid` (Client Order ID) idempoten** (`sha256(f"{signal_id}:{user_id}:{leg}")[:32]`) agar tidak pernah terjadi *double entry* saat jaringan *retry*.
3. **60-Second Reconciliation & Watchdog (`services/reconciler/`):**
   * Membandingkan tabel `user_positions` di Supabase vs posisi & *open orders* aktual di Hyperliquid setiap 60 detik dan saat *startup*, memastikan *Hard SL* selalu aktif dan state `OPEN_INITIAL → BEP_ARMED → TP2_FILLED → RUNNER_TRAILING → CLOSED` selalu sinkron.

---

## 4. Lima Modul Pengaman Wajib Khusus Hyperliquid Perpetual Futures (`services/executor/hl_perps_guards.py`)

Karena eksekusi **`BTC`** dan **`PAXG` (`XAU/USD`)** berjalan di pasar **Perpetual Futures Hyperliquid**, *executor* wajib mengimplementasikan 5 modul pengaman berikut:

### 4.1 Basis Offset Sync (`XAU/USD` Spot → `PAXG-PERP`)

Sinyal dihitung dari data `XAU/USD` spot, tetapi order dikirim ke `PAXG-PERP`. Hitung jarak SL/TP secara proporsional lalu proyeksikan ke harga *live* `PAXG-PERP` ($P_{\text{paxg}}$):

$$
d_{\text{SL, pct}} = \frac{|P_{\text{xau, entry}} - P_{\text{xau, SL}}|}{P_{\text{xau, entry}}}, \quad P_{\text{paxg, SL}} = P_{\text{paxg}} \cdot (1 - \text{side} \cdot d_{\text{SL, pct}})
$$

*(Cegah eksekusi jika basis selisih $|P_{\text{paxg}} - P_{\text{xau}}| / P_{\text{xau}} > 0.015$ / 1.5%.)*

### 4.2 Isolated Margin & Auto `update_leverage`

Sebelum menempatkan order baru pada simbol `coin` (`BTC` atau `PAXG`), panggil:

```python
exchange.update_leverage(leverage=user_cfg.max_leverage, name=coin, is_cross=False)
```

Mode **Isolated Margin (`is_cross=False`)** memastikan kejadian *flash crash* pada 1 posisi tidak pernah melikuidasi seluruh saldo USDC user. Tambahkan pula *Effective Leverage Cap* (`<= 5x` BTC, `<= 10x` PAXG) dan *Free Margin Guard* (`>= 70%`).

### 4.3 Hyperliquid Metadata Precision Fetcher (`szDecimals` & 5 Significant Figures)

Saat *startup* (dan *refresh* tiap 6 jam), tarik `POST https://api.hyperliquid.xyz/info` (`{"type": "meta"}`) untuk mengambil `szDecimals` tiap kontrak (`BTC`, `PAXG`), lalu format seluruh harga dan kuantitas sebelum dikirim:

```python
def format_hl_price(price: float, sz_decimals: int) -> float:
    # Aturan Hyperliquid: maks 5 significant figures & maks (6 - sz_decimals) desimal untuk perps
    if price > 100_000:
        return round(price)
    return round(float(f"{price:.5g}"), max(0, 6 - sz_decimals))

def format_hl_size(size: float, sz_decimals: int) -> float:
    factor = 10 ** sz_decimals
    return math.floor(size * factor) / factor  # Selalu floor agar tidak melebihi risk cap
```

### 4.4 Hourly Funding Rate Guard & Funding-Adjusted True BEP

Hyperliquid menyelesaikan *funding rate* **setiap 1 jam** ([Dwellir 2026](https://www.dwellir.com/blog/hyperliquid-fees-explained)). Rumus **True BEP** wajib memasukkan akumulasi *funding* yang sudah dibayar posisi ($F_{\text{acc, USD}}$):

$$
P_{\text{BEP}} = P_{\text{entry}} + \text{side} \cdot \left(\frac{\text{Fee}_{\text{rt}} + F_{\text{acc, USD}}}{\text{Qty}_{\text{rem}}} + \text{Spread}_{\text{est}} + 0.10 \cdot \text{ATR}_{14}\right)
$$

Jika *hourly funding rate* melawan posisi melebihi `0.05%/jam` selama 3 jam berturut-turut pada posisi profit, perketat *trailing stop* otomatis.

### 4.5 Weekend Liquidity & Spread Guard (Khusus `PAXG-PERP`)

Karena pasar emas fisik/COMEX tutup pada akhir pekan, `PAXG-PERP` memiliki likuiditas lebih tipis di Sabtu–Minggu:

* **Hard Rule:** Blokir **entry baru** `PAXG` mulai **Jumat `20:45 UTC` hingga Minggu `22:15 UTC`**, **ATAU** kapan saja *L2 orderbook spread* `PAXG` $> 0.15\%$. Posisi terbuka tetap dikelola SL/TP/BEP, sementara `BTC` tetap berjalan penuh 24/7.

---

## 5. Skema Database Supabase PostgreSQL (`infra/supabase/migrations/001_meridix_rls.sql`)

Pastikan tabel berikut terpasang lengkap dengan **Row-Level Security (RLS)** aktif:

1. **`profiles`**: `id (UUID)`, `email`, `wallet_address`, `role ('SUPER_ADMIN' | 'TRADER_PRO' | 'TRADER_FREE')`, `telegram_chat_id`, `created_at`.
2. **`subscriptions`** *(Wajib untuk Model HYBRID)*: `id`, `user_id`, `plan_code ('FREE' | 'PRO_MONTHLY')`, `status ('ACTIVE' | 'EXPIRED' | 'CANCELLED')`, `provider ('ADMIN_TESTNET' | 'MIDTRANS' | 'STRIPE' | 'CRYPTO_USDC')`, `amount_usd`, `current_period_start`, `current_period_end`.
3. **`user_wallet_connections`**: `user_id`, `network ('HYPERLIQUID_TESTNET' | 'HYPERLIQUID_MAINNET')`, `user_main_address`, `agent_public_address`, `encrypted_agent_private_key (AES-256-GCM)`, `builder_fee_approved`, `approved_max_fee_bps`.
4. **`user_bot_configs`**: `user_id`, `bot_enabled`, `strategy_mode ('V12_SNIPER' | 'V10_TREND_SMC')`, `enabled_assets (ARRAY['BTC','PAXG'])`, `risk_per_trade_pct`, `max_leverage`, `daily_loss_limit_pct`.
5. **`master_signals`**: `id`, `asset`, `hl_symbol ('BTC' | 'PAXG')`, `timeframe`, `side`, `entry_price`, `sl_price`, `tp1_price`, `tp2_price`, `evidence_dossier (JSONB)`, `created_at`.
6. **`user_positions`**: `id`, `user_id`, `signal_id`, `hl_symbol`, `cloid`, `state`, `entry_price`, `current_sl`, `qty_initial`, `qty_remaining`, `accumulated_funding_usd`, `builder_fee_paid_usd`, `realized_pnl_usd`, `exit_reason`, `autopsy_json (JSONB)`.
7. **`revenue_ledger`** *(Dashboard Pendapatan Owner)*: `id`, `user_id`, `source ('SUBSCRIPTION' | 'BUILDER_FEE')`, `amount_usd`, `tx_hash_or_invoice`, `recorded_at`.

---

## 6. Meridix Dark UI/UX Specification (`apps/web/`)

Mengacu penuh pada sistem desain gelap **Crypsell-inspired**:

* **Palette:** Canvas `#13151B`, Sidebar & Card `#1A1D26`, Elevated Surface/Input `#222632`, Border `#2A2F3D`, Primary Mint `#10E598`, Coral Bearish `#F24E5E`, Amber BEP `#F59E0B`.
* **Navigasi Sidebar Kiri (`240px`):** Logo `MERIDIX` (`#10E598`), `Dashboard`, `Signals`, `My Bot & Wallet` (3-Step Wizard: *Connect MetaMask → ApproveAgent → ApproveBuilderFee*), `Subscription & Plan`, `Market` (`BTC`, `PAXG/XAU`, `Large Walls`), `Analytics` (*collapsible tree*: `Performance`, `Backtest Lab`, `Loss Autopsy`, `Cycle & Macro`), `Calendar`, dan menu khusus `/admin` (hanya tampil untuk `SUPER_ADMIN`).
* **Grid Utama 12-Kolom:** Live Ticker Strip (`BTC`, `XAU/PAXG`) → Baris 1: **Candlestick + Volume Chart** (8 kol) + **Recent Executions** (4 kol) → Baris 2: **Market Overview & Active Bots Table** (8 kol) + **Your Assets & Glowing Mint Equity Curve** (4 kol).

---

## 7. Local Laptop Testing Playbook (Phase 1 — Sekarang) & Pakaicloud Migration (Phase 2 — Bulan Depan)

### 7.1 Environment Variables Template (`.env.local`)

```bash
# Mode & Network (WAJIB testnet selama testing lokal)
APP_ENV=local
HYPERLIQUID_NETWORK=testnet
MERIDIX_BUILDER_ADDRESS=0xdefBde7C8Fbf4b48f940566Cb5fC262347Fa089F
MERIDIX_BUILDER_FEE_TENTHS_BPS=50

# Security (Generate 32-byte random hex: openssl rand -hex 32)
MERIDIX_MASTER_KEY=<32_byte_hex_secret>
MERIDIX_ADMIN_TOKEN=<strong_admin_token>

# Supabase (Free Tier — Singapore ap-southeast-1)
SUPABASE_URL=https://<project-ref>.supabase.co
SUPABASE_ANON_KEY=<anon_key>
SUPABASE_SERVICE_ROLE_KEY=<service_role_key>

# Market Data & Macro ($0 Free Tier + Multi-Key Fallback)
FRED_API_KEYS=<your_fred_key_1>,<optional_key_2>
REDIS_URL=redis://redis:6379/0

# Optional Telegram Alerts
TELEGRAM_BOT_TOKEN=
TELEGRAM_ADMIN_CHAT_ID=
```

### 7.2 Urutan Menjalankan & Menguji di Laptop Lokal

1. **Database:** Jalankan `001_meridix_rls.sql` di Supabase SQL Editor (atau gunakan container Postgres lokal di `docker-compose.local.yml` jika ingin 100% offline).
2. **Backend + Redis:** Jalankan `docker compose -f infra/docker-compose.local.yml up --build` (menyalakan FastAPI `:8000`, Redis `:6379`, Signal Engine V12, Fan-Out Executor, VADER RSS Worker, dan Reconciler).
3. **Frontend:** Masuk ke `apps/web`, jalankan `npm install && npm run dev` (`http://localhost:3000`).
4. **Checklist Uji End-to-End Testnet (2 Wallet MetaMask Berbeda):**
   * Uji Register user baru → otomatis mendapat role `TRADER_FREE` (tidak bisa nyalakan bot sebelum punya subscription).
   * Aktifkan Pro via `/admin/grant-pro` untuk 2 akun tester → upgrade ke `TRADER_PRO`.
   * Hubungkan **2 alamat MetaMask berbeda** di **Hyperliquid Testnet** (pakai USDC *faucet* gratis), tanda tangani `ApproveAgent` dan `ApproveBuilderFee` (`0xdefBde7C8Fbf4b48f940566Cb5fC262347Fa089F`).
   * Trigger 1 sinyal uji `BTC` dan 1 sinyal uji `PAXG`: verifikasi **Basis Sync**, **Isolated Margin**, **Precision Rounding** (0 rejected orders), **Hard SL (`reduceOnly`)**, **Staged TP1 → True BEP**, **Isolasi Error** (1 user saldo habis tidak mengganggu user ke-2), dan **Builder Fee tercatat di Hyperliquid Testnet**.

### 7.3 Checklist Migrasi ke Pakaicloud Bulan Depan (Zero Rewrite!)

Saat membeli VPS **Pakaicloud `Standard (TURBO)`** (`2 vCPU · 2 GB RAM · 30 GB NVMe · 1 Dedicated IPv4 · JKT-CYBER · Ubuntu 24.04 LTS · Docker & Compose · Meridix Prod Engine / meridix-api-01`) bulan depan:

1. Isi nomor HP di profil Pakaicloud, selesaikan order `Rp54.000/bln`, lalu login SSH ke IP Dedicated VPS.
2. `git clone` repo `meridix`, salin `.env.prod` (ubah `APP_ENV=production`), jalankan `docker compose -f infra/docker-compose.prod.yml up -d`.
3. Pasang **Caddy** reverse proxy dengan domain `api.meridix.xyz` (atau DuckDNS sementara) untuk HTTPS/WSS otomatis.
4. Deploy `apps/web` ke **Vercel** dan arahkan `NEXT_PUBLIC_API_URL` ke URL HTTPS VPS Pakaicloud.
5. Ubah `HYPERLIQUID_NETWORK=mainnet` **hanya setelah** uji *canary* modal kecil (`$50–$100` USDC) berjalan mulus 7–14 hari!

---

## 8. Phased Implementation Sprints untuk Gemini 4 Carbon (Fokus Local Testing Dulu)

### Sprint 1 — Hybrid Billing Schema, RBAC & Supabase RLS (Hari 1–2)

1. Tambahkan tabel `subscriptions` dan `revenue_ledger` ke `infra/supabase/migrations/001_meridix_rls.sql` + kebijakan RLS ketat.
2. Implementasikan `services/api/billing_guard.py` (cek `TRADER_PRO` + `ACTIVE subscription` + `builder_fee_approved`) dan endpoint admin `POST /admin/grant-pro` serta `POST /admin/kill-switch`.
3. **Acceptance Criteria:** `pytest tests/test_rbac_and_billing.py` lulus 100%; user `TRADER_FREE` atau *expired subscription* otomatis ditolak saat mencoba mengaktifkan bot.

### Sprint 2 — Hyperliquid Perps Executor + 5 Safety Guards (Hari 3–5)

1. Implementasikan `services/executor/hl_perps_guards.py`: **Basis Offset Sync (`XAU/USD → PAXG`)**, **Isolated Margin + `update_leverage`**, **Metadata Precision Fetcher (`szDecimals` & 5 sig-figs)**, **Funding-Adjusted True BEP**, dan **PAXG Weekend/Spread Guard**.
2. Integrasikan ke Fan-Out Worker dengan idempotent `cloid`, *exchange-side Hard SL (`reduceOnly`)*, injeksi `builder={"b": MERIDIX_BUILDER_ADDRESS, "f": 50}`, dan *60-second reconciler*.
3. **Acceptance Criteria:** Unit & integration test pada Hyperliquid Testnet lulus 100% dengan `0` *rejected orders* akibat presisi desimal dan `0` *double entries* pada simulasi *retry*.

### Sprint 3 — Meridix Dark UI (`apps/web`) + 3-Step Wallet Wizard & Admin Console (Hari 6–8)

1. Bangun / rapikan dashboard Next.js 15 mengikuti sistem warna `#13151B` + `#10E598`, lengkapi **3-Step Non-Custodial Wizard** (`Connect → ApproveAgent → ApproveBuilderFee`), halaman **Subscription & Billing**, dan panel **`SUPER_ADMIN`** (Kill-Switch + Revenue Ledger: Subscription + Builder Fees).
2. **Acceptance Criteria:** Seluruh halaman berjalan mulus di `http://localhost:3000` terhubung ke backend lokal (`ws://localhost:8000/ws/live`).

### Sprint 4 — Local 2-Wallet Testnet Soak Test & Production Readiness Pack (Hari 9–12)

1. Jalankan `docker-compose.local.yml` di laptop bersama 2 wallet MetaMask berbeda di Hyperliquid Testnet; verifikasi pemakaian RAM `< 1.1 GB` (siap untuk VPS Pakaicloud 2 GB bulan depan).
2. Siapkan `infra/docker-compose.prod.yml` + `Caddyfile` + skrip *deploy* 1 perintah untuk migrasi mulus ke Pakaicloud bulan depan.
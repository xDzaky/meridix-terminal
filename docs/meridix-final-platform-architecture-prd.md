# MERIDIX — Final Master PRD, System Architecture & UI/UX Blueprint (Non-Custodial Multi-User 24/7 Trading Bot Platform)

**Brand Name:** **MERIDIX** *(Global Quantitative Trading Intelligence & Non-Custodial 24/7 Bot Platform)*\
**Target Assets:** `BTC/USDT`, `ETH/USDT`, `XAU/USD` (Gold Perps / CFD)\
**Builder Fee Wallet (Arbitrum Sepolia / Hyperliquid EVM):** `0xdefBde7C8Fbf4b48f940566Cb5fC262347Fa089F`\
**Core Quant Engine:** `xDzaky/rt-market` (V12 Cycle Theory + Large Orderbook Walls + MTF SMC/ICT + V10 Pure Real 1H)\
**Target Coding Agent:** **Gemini 4 Carbon**\
**Infrastructure Target:** **Vercel** (Frontend) + **AWS Lightsail / EC2** (`$100` Free Credit, `ap-southeast-1` / `ap-southeast-2`) + **Supabase** (Auth & PostgreSQL RLS) + **Hyperliquid Testnet → Mainnet**

---

## 1. Executive Summary & Non-Custodial Business Model

**Meridix** mengubah mesin kuantitatif `rt-market` menjadi platform SaaS bot trading global berbasis **100% Non-Custodial Architecture** (*beda user = beda wallet*, platform tidak pernah menyimpan modal trading user):

1. **Zero Custody Risk:** Dana setiap user tetap berada di **wallet pribadi user masing-masing** (MetaMask / Rabby / Phantom → akun Hyperliquid milik user). Bot Meridix hanya mendapatkan izin **Trade-Only Agent Wallet** (secara kriptografis tidak bisa menarik/transfer dana).
2. **Automated On-Chain Revenue (Per-Trade Builder Fee):** Setiap user menandatangani izin **`ApproveBuilderFee`** satu kali di frontend. Setiap kali bot Meridix mengeksekusi order atas nama user, protokol Hyperliquid secara otomatis memotong *builder fee* (mis. `0.03%–0.05%`, maksimal protokol `0.1%` perps) dan mengirimkannya langsung ke **Meridix Builder Wallet (`0xdefBde7C8Fbf4b48f940566Cb5fC262347Fa089F`)** secara *on-chain* ([Hyperdash Builder Codes](https://hyperdash.com/learn/hyperliquid-builder-codes-explained-how-third-party-apps-earn-fees-on-chain); [Dwellir Fees](https://www.dwellir.com/blog/hyperliquid-fees-explained)).
3. **Zero-AI-Cost MVP Operations:** Tahap MVP berjalan **`$0/bulan`** untuk data pasar, makro, & sentimen (Binance/Hyperliquid Public WS, Deribit Options, Mempool, FRED API, CFTC COT, ForexFactory JSON, Alternative.me F&G, dan `vaderSentiment` + Loughran-McDonald Financial Lexicon), sementara server AWS berjalan menggunakan kredit `$100` (berlaku 183 hari).

---

## 2. Role-Based Access Control (RBAC — 3 Core Roles)

Platform Meridix menggunakan **3 Role** yang jelas untuk menjaga keamanan, monetisasi, dan skalabilitas global:

| Role | Target Pengguna | Hak Akses & Fitur Utama | Batasan Keamanan |
| :--- | :--- | :--- | :--- |
| **`SUPER_ADMIN`** | Pemilik Platform (Kamu) | Dashboard kesehatan sistem 24/7, **Global Emergency Kill-Switch** (pause semua bot), promosi versi strategi (`Champion / Challenger`), pantau total volume & pendapatan *Builder Fee* (`0xdefBde...`), kelola role user & status *maintenance*. | **Tidak bisa** melihat *private key* wallet utama user dan **tidak bisa** melakukan *withdraw* dana user. |
| **`TRADER_PRO`** | User Bot Aktif (Connected Wallet) | Connect wallet pribadi (`MetaMask`/`Rabby`), tanda tangan `ApproveAgent` + `ApproveBuilderFee`, atur parameter pribadi (`Risk 0.5%–1.5%`, `Leverage Cap`, pilihan aset `BTC`/`ETH`/`XAU`, mode `V12 Sniper` vs `V10 Trend`), nyalakan/pause bot 24/7, akses *Trade Evidence Dossier* & notifikasi Telegram pribadi. | Hanya bisa membaca/mengubah data milik sendiri (dikunci oleh **Supabase PostgreSQL Row-Level Security / RLS**). |
| **`TRADER_FREE`** | User Baru / Funnel Medsos (TikTok, X, IG) | Register via Email atau *Sign-In With Ethereum (SIWE)*, akses Dashboard live price, **Demo / Paper Simulator** (saldo virtual `$625` / `Rp10 jt`), Backtest Lab historis, dan *signal preview*. | Tidak memiliki akses *auto-execution* live ke exchange/Hyperliquid sampai upgrade/connect wallet aktif. |

---

## 3. Complete Tech Stack Specification (RAM-Optimized for 2 GB AWS Server)

| Layer | Teknologi | Hosting & Biaya MVP | Peran Spesifik |
| :--- | :--- | :--- | :--- |
| **Frontend Web App** | **Next.js 15 (App Router)**, TypeScript, Tailwind CSS, `shadcn/ui` | **Vercel** (`$0`, `*.vercel.app`) | UI Dashboard Meridix bergaya *Crypsell Dark*, responsive, SSR/CSR cepat. |
| **Web3 Wallet & Signing** | **`wagmi` v2**, **`viem`**, **`RainbowKit`** | Client-side (`$0`) | Connect MetaMask/Rabby (Arbitrum Sepolia / Mainnet), EIP-712 signing untuk `ApproveAgent` & `ApproveBuilderFee`. |
| **Financial Charting** | **TradingView `lightweight-charts`** + **`Recharts`** | Client-side (`$0`) | Candlestick + Volume Histogram + Overlay `SMC/VWAP/SL/BEP/TP` + Glowing Mint Equity Curve. |
| **Auth & Primary DB** | **Supabase** (PostgreSQL 16 + Auth + RLS) | **Supabase Free Tier** (`$0`, 500 MB) | Manajemen user (`TRADER_FREE`, `TRADER_PRO`, `SUPER_ADMIN`), konfigurasi bot per user, *trade ledger*, dan *evidence dossiers*. |
| **Backend API & Daemon** | **Python 3.11+**, **FastAPI**, **Uvicorn**, **Docker Compose** | **AWS Lightsail** (`2 vCPU / 2 GB RAM`, `~$10–12/bln` dari kredit `$100`) | 1 Centralized Signal Engine (`rt-market` V12) + Isolated Fan-Out Executor Workers + REST/WebSocket `/ws/live`. |
| **Message Bus & Queue** | **Redis 7** (container lokal di AWS Lightsail) | Di dalam AWS VPS (`$0`) | Pub/Sub sinyal real-time + antrean eksekusi terisolasi per user (*error 1 user tidak mengganggu user lain*). |
| **Execution Venue** | **Hyperliquid Python SDK** (`hyperliquid-python-sdk`) | **Testnet → Mainnet** (`$0`) | Eksekusi order non-custodial via *Agent Wallet* + injeksi otomatis `builder: {"b": "0xdefBde...", "f": 50}`. |
| **Free Data & Sentiment** | `cryptofeed`, `ccxt`, `dukascopy-go`, `fredapi`, `cftc-cot`, `vaderSentiment`, RSS | AWS VPS + **GitHub Actions Cron** (`$0`) | Data pasar real-time, L2 Large Walls, FRED/COT/F&G, & sentimen ringan `< 20 MB RAM` (tanpa PyTorch berat). |
| **Security & Secrets** | **AES-256-GCM Envelope Encryption** (upgrade ke **AWS KMS** saat produksi) | AWS (`$0` / `~$1/bln` KMS) | Enkripsi *Agent Private Key* di database; **Static IP** AWS untuk whitelist. |
| **Monitoring & Alerts** | **Telegram Bot API** + **Uptime Kuma** | Di dalam AWS VPS (`$0`) | Alert sinyal/TP/BEP/SL per user, heartbeat watchdog 24/7, dan admin kill-switch. |

---

## 4. Visual Design System & UI/UX Specification (Mengacu pada Referensi `Crypto-Trading-Dashboard.jpeg`)

Desain **Meridix** mengadaptasi tata letak, kontras, dan estetika premium dari referensi `Crypto-Trading-Dashboard.jpeg` untuk kebutuhan terminal bot trading kuantitatif:

### 4.1 Design Tokens (Tailwind CSS / CSS Variables)

* **Canvas Background:** `#13151B` (Deep Charcoal Navy)
* **Sidebar & Primary Card Surface:** `#1A1D26` (`rounded-2xl`, `border border-[#2A2F3D]`)
* **Inner Elevated Surface / Transaction Row / Inputs:** `#222632` (`rounded-xl`)
* **Primary Brand & Bullish Accent:** `#10E598` (Mint Emerald Neon — logo mark, bullish candle, glowing equity curve, tombol aksi `Auto-Trade`, badge profit)
* **Bearish / SL / Danger Accent:** `#F24E5E` (Coral Red — bearish candle, badge negatif, indikator SL)
* **Warning / BEP Accent:** `#F59E0B` (Amber)
* **Typography:** `Inter` / `Plus Jakarta Sans` untuk UI + `JetBrains Mono` dengan `font-variant-numeric: tabular-nums` untuk seluruh angka harga, PnL, dan persentase.

### 4.2 Struktur Layout & Komponen Utama

1. **Left Fixed Sidebar (`240px`):**
   * Header Logo: Ikon geometris **Meridix** (Mint `#10E598`) + teks **`MERIDIX`**.
   * Menu Utama (mengikuti struktur *collapsible tree* dengan garis konektor vertikal halus):
     * `Dashboard` *(Active Pill `#222632`)*
     * `Signals` *(dengan badge angka sinyal aktif)*
     * `My Bot & Wallet` *(Status Agent Wallet, Builder Fee, Toggle Auto-Trade, Risk & Leverage)*
     * `Market` *(XAU/USD, BTC/USDT, ETH/USDT, Large Orderbook Walls)*
     * `Analytics` (expandable tree): `Performance`, `Backtest Lab`, `Loss Autopsy`, `Cycle & Macro`
     * `Calendar` *(High-Impact Economic Blackouts)*
   * Footer Sidebar: Kartu **`Network Mode`** (`Arbitrum Sepolia / Testnet` atau `Mainnet Pro`) + tombol **`Disconnect / Log Out`**.
2. **Top Utility Bar & Live Ticker Strip:**
   * Baris 1: Kiri = `Select dates` + `Filter` (Asset / Strategy Mode); Kanan = Notification Bell, Search, **User Profile + Wallet Chip** (`0x...` + Role Badge), dan tombol **Pause Bot**.
   * Baris 2 (`Dashboard Overview` strip): Kiri = Judul halaman; Kanan = **Inline Live Price Pills** untuk `BTC/USDT`, `XAU/USD`, dan `ETH/USDT` lengkap dengan ikon aset & badge hijau/merah `% 24h`.
3. **Main 12-Column Asymmetric Grid:**
   * **Top-Left (8 cols) — `Portfolio & Market Performance`:** Chart **Candlestick + Volume Histogram** (Mint `#10E598` / Coral `#F24E5E`, *dashed crosshair* dengan pil tanggal mengambang seperti `7 May`, tombol toggle `SMC OB`, `VWAP`, `SuperTrend`, `Walls`, dan `Entry/SL/BEP/TP`).
   * **Top-Right (4 cols) — `Recent Executions`:** Kartu bertumpuk (`#222632`) menampilkan ikon aset, jenis aksi (`BTC LONG · TP1 + BEP`), timestamp relatif (`2 hours ago`), dan nominal PnL (`+$154.25` / `+2.4R`).
   * **Bottom-Left (8 cols) — `Market Overview & Active Strategies`:** Tabel bersih dengan kolom `Asset`, `Current Price`, `Last 24h`, `Cycle / Regime`, `Signal`, dan tombol aksi Mint `#10E598` (`Trade` / `Configure`).
   * **Bottom-Right (4 cols) — `Your Assets`:** Total ekuitas besar (`$...` / `Rp...` + badge hijau `%` pertumbuhan) di atas **Glowing Mint Area/Line Chart** (`#10E598` dengan titik node putih bersinar).

---

## 5. System Architecture: Centralized Signal → Isolated Multi-User Fan-Out

Untuk menjaga penggunaan CPU & RAM di bawah `2 GB` pada AWS Lightsail walau ada puluhan user:

1. **Layer 1 — Single Centralized Signal Engine (`services/signal_engine`):**
   * Hanya berjalan **1 proses** untuk seluruh platform.
   * Menghisap feed publik real-time (`Binance`/`Hyperliquid` L2 & trades, `Dukascopy`/`TwelveData` XAU, `FRED`, `CFTC COT`, `Alternative.me F&G`, `RSS + VADER Lexicon`).
   * Menjalankan `rt-market` V12 (*Cycle Theory + Large Walls + MTF SMC/ICT + V10 Pure Real 1H*).
   * Begitu sinyal valid terbit pada *bar close*, menerbitkan 1 JSON event ke Redis Stream `meridix:signals:live`.
2. **Layer 2 — Multi-User Fan-Out Execution Engine (`services/fanout_executor`):**
   * Membaca event dari `meridix:signals:live`, mengambil daftar user `TRADER_PRO` yang mengaktifkan aset tersebut (`bot_enabled = true` & `agent_approved = true`).
   * Memasukkan job eksekusi terpisah per `user_id` ke Redis Queue agar **kegagalan/saldo kurang pada User A tidak pernah menunda eksekusi User B**.
   * Untuk setiap user:
     1. Dekripsi `encrypted_agent_private_key` di memori (tidak pernah ditulis ke log!).
     2. Cek **Per-User Risk Firewall** (`Daily Loss Limit -2%`, `Max Trades/Day`, `Free Margin >= 70%`, `Effective Leverage Cap`).
     3. Hitung ukuran posisi sesuai ekuitas akun Hyperliquid masing-masing user.
     4. Kirim order ke Hyperliquid via `hyperliquid-python-sdk` dengan menyertakan parameter **Builder Fee**:

        ```python
        builder_param = {
            "b": "0xdefBde7C8Fbf4b48f940566Cb5fC262347Fa089F",
            "f": 50,  # 50 tenths of a bps = 0.05% per fill (sesuai persetujuan user)
        }
        ```
     5. Pasang **Hard SL di sisi exchange** + **Staged TP1 (`BEP`) / TP2 / Runner** dan simpan `TradeEvidenceDossier` ke PostgreSQL Supabase.
3. **Layer 3 — 60-Second Reconciliation & Watchdog (`services/reconciler`):**
   * Setiap 60 detik memverifikasi kesesuaian antara tabel `user_positions` di DB vs posisi aktual di Hyperliquid untuk setiap user aktif, menangani *crash recovery*, dan mengirim ringkasan ke Telegram.

---

## 6. Database Schema (Supabase PostgreSQL + Row-Level Security)

```sql
-- 1. User Profiles & RBAC
CREATE TABLE profiles (
  id UUID PRIMARY KEY REFERENCES auth.users(id) ON DELETE CASCADE,
  email TEXT UNIQUE,
  wallet_address TEXT UNIQUE,
  role TEXT NOT NULL DEFAULT 'TRADER_FREE' CHECK (role IN ('SUPER_ADMIN', 'TRADER_PRO', 'TRADER_FREE')),
  telegram_chat_id TEXT,
  created_at TIMESTAMPTZ DEFAULT NOW()
);

-- 2. Non-Custodial Wallet & Agent Connections (Beda User = Beda Wallet)
CREATE TABLE user_wallet_connections (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id UUID NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
  network TEXT NOT NULL DEFAULT 'HYPERLIQUID_TESTNET' CHECK (network IN ('HYPERLIQUID_TESTNET', 'HYPERLIQUID_MAINNET')),
  user_main_address TEXT NOT NULL,
  agent_public_address TEXT NOT NULL,
  encrypted_agent_private_key TEXT NOT NULL,  -- AES-256-GCM / AWS KMS
  builder_fee_approved BOOLEAN DEFAULT FALSE,
  approved_max_fee_bps INT DEFAULT 50,
  is_active BOOLEAN DEFAULT TRUE,
  created_at TIMESTAMPTZ DEFAULT NOW(),
  UNIQUE(user_id, network)
);

-- 3. Per-User Bot Configuration
CREATE TABLE user_bot_configs (
  user_id UUID PRIMARY KEY REFERENCES profiles(id) ON DELETE CASCADE,
  bot_enabled BOOLEAN DEFAULT FALSE,
  strategy_mode TEXT DEFAULT 'V12_SNIPER' CHECK (strategy_mode IN ('V12_SNIPER', 'V10_TREND_SMC')),
  enabled_assets TEXT[] DEFAULT ARRAY['BTC/USDT', 'XAU/USD'],
  risk_per_trade_pct NUMERIC(4,2) DEFAULT 1.00 CHECK (risk_per_trade_pct BETWEEN 0.25 AND 2.00),
  max_leverage INT DEFAULT 5 CHECK (max_leverage BETWEEN 1 AND 20),
  daily_loss_limit_pct NUMERIC(4,2) DEFAULT 2.00,
  updated_at TIMESTAMPTZ DEFAULT NOW()
);

-- 4. Master Signals & Evidence Dossier (Generated Once by Signal Engine)
CREATE TABLE master_signals (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  asset TEXT NOT NULL,
  timeframe TEXT NOT NULL,
  side TEXT NOT NULL CHECK (side IN ('LONG', 'SHORT')),
  strategy_mode TEXT NOT NULL,
  entry_price NUMERIC NOT NULL,
  sl_price NUMERIC NOT NULL,
  tp1_price NUMERIC NOT NULL,
  tp2_price NUMERIC NOT NULL,
  evidence_dossier JSONB NOT NULL,
  created_at TIMESTAMPTZ DEFAULT NOW()
);

-- 5. Per-User Executed Positions & Staged TP/BEP State
CREATE TABLE user_positions (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id UUID NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
  signal_id UUID REFERENCES master_signals(id),
  asset TEXT NOT NULL,
  side TEXT NOT NULL,
  state TEXT NOT NULL DEFAULT 'OPEN_INITIAL', -- OPEN_INITIAL | BEP_ARMED | TP2_FILLED | RUNNER_TRAILING | CLOSED
  entry_price NUMERIC NOT NULL,
  current_sl NUMERIC NOT NULL,
  qty_initial NUMERIC NOT NULL,
  qty_remaining NUMERIC NOT NULL,
  realized_pnl_usd NUMERIC DEFAULT 0,
  builder_fee_paid_usd NUMERIC DEFAULT 0,
  exit_reason TEXT,
  autopsy_json JSONB,
  opened_at TIMESTAMPTZ DEFAULT NOW(),
  closed_at TIMESTAMPTZ
);

-- Enable Strict Row-Level Security (RLS)
ALTER TABLE profiles ENABLE ROW LEVEL SECURITY;
ALTER TABLE user_wallet_connections ENABLE ROW LEVEL SECURITY;
ALTER TABLE user_bot_configs ENABLE ROW LEVEL SECURITY;
ALTER TABLE user_positions ENABLE ROW LEVEL SECURITY;
```

---

## 7. Monorepo Directory Structure (`meridix/`)

```text
meridix/
├── apps/
│   └── web/                        # Next.js 15 + Tailwind + RainbowKit + Lightweight Charts (Deploy -> Vercel)
│       ├── app/
│       │   ├── (auth)/login/       # Email + Sign-In With Ethereum (SIWE)
│       │   ├── dashboard/          # Crypsell-inspired Meridix Dark Dashboard
│       │   ├── bot-setup/          # Connect Wallet -> ApproveAgent -> ApproveBuilderFee Wizard
│       │   ├── analytics/          # Performance, Backtest Lab, Loss Autopsy, Cycle & Macro
│       │   └── admin/              # SUPER_ADMIN Kill-Switch, Revenue & System Health
│       └── components/             # SidebarTree, TickerStrip, CandleChart, EquityGlowChart, RecentExecutions
├── services/
│   ├── engine/                     # Core rt-market V12 Quant Engine (1 Centralized Process)
│   ├── api/                        # FastAPI REST + WebSocket Server + Supabase JWT Auth
│   ├── executor/                   # Isolated Multi-User Hyperliquid Fan-Out Workers + Reconciler
│   └── sentiment_rss/              # Lightweight VADER + Financial Lexicon RSS Worker (< 20 MB RAM)
├── infra/
│   ├── docker-compose.prod.yml     # API + Signal Engine + Fan-Out Worker + Redis + Uptime Kuma
│   ├── aws/                        # Lightsail / EC2 setup scripts (via Agent Toolkit for AWS)
│   └── github_actions/             # Free daily/weekly cron for FRED, CFTC COT & Economic Calendar
└── .env.example                    # MERIDIX_BUILDER_ADDRESS=0xdefBde7C8Fbf4b48f940566Cb5fC262347Fa089F
```

---

## 8. Phased Deployment Roadmap (Action Plan untuk Gemini 4 Carbon)

### Sprint 1 — Monorepo Bootstrap, Supabase Auth/RLS & Security Core (Hari 1–3)

1. Inisialisasi monorepo `meridix/`, hubungkan *core* strategi dari `xDzaky/rt-market` V12 ke `services/engine/`.
2. Jalankan migrasi SQL + kebijakan **Row-Level Security (RLS)** di Supabase (pastikan User A tidak bisa query baris User B).
3. Implementasikan modul enkripsi `AES-256-GCM` untuk `encrypted_agent_private_key` dengan *master key* di environment AWS (tidak pernah masuk Git).
4. **Acceptance Criteria:** Test RLS lulus 100%; registrasi user baru otomatis mendapat role `TRADER_FREE`.

### Sprint 2 — Meridix Dark UI/UX (Vercel) & Web3 Non-Custodial Onboarding (Hari 4–7)

1. Bangun frontend Next.js 15 di `apps/web/` mengikuti persis sistem desain `Crypto-Trading-Dashboard.jpeg` (`#13151B` canvas, `#1A1D26` cards, `#10E598` mint glow, `#F24E5E` coral red, *collapsible sidebar tree*, *ticker strip*, *candlestick + volume*, *recent executions*, *market overview table*, dan *glowing equity chart*).
2. Bangun **3-Step Non-Custodial Connect Wizard**: (1) Connect MetaMask/Rabby (`Arbitrum Sepolia` / `Hyperliquid Testnet`), (2) Generate & Sign **`ApproveAgent`** (trade-only), (3) Sign **`ApproveBuilderFee`** ke alamat **`0xdefBde7C8Fbf4b48f940566Cb5fC262347Fa089F`** (`max 0.05%`).
3. Deploy `apps/web/` ke **Vercel** (`*.vercel.app`).

### Sprint 3 — Centralized V12 Engine + Multi-User Fan-Out Executor di AWS (Hari 8–11)

1. Gunakan **Agent Toolkit for AWS** untuk men-deploy **AWS Lightsail (`2 vCPU / 2 GB RAM`, region `ap-southeast-1` Singapura atau `ap-southeast-2`)** + Static IP menggunakan kredit `$100`.
2. Deploy `infra/docker-compose.prod.yml` (FastAPI + Signal Engine + Redis + Fan-Out Worker + VADER RSS Sentiment + Reconciler).
3. Pasang **GitHub Actions Cron** gratis untuk menarik FRED API (pakai *cache* 12 jam, *multi-key fallback*), CFTC COT, dan ForexFactory Calendar ke Supabase.
4. **Acceptance Criteria:** Total pemakaian RAM di AWS `< 1.2 GB` (aman dari OOM); sinyal V12 muncul *real-time* di frontend Vercel lewat WebSocket.

### Sprint 4 — End-to-End Multi-User Testnet Validation (Hari 12–16)

1. Uji dengan **2 akun MetaMask berbeda** pada **Hyperliquid Testnet** (USDC *faucet* gratis):
   * Verifikasi **beda user = beda wallet**, ukuran posisi menyesuaikan saldo & *risk %* masing-masing user.
   * Verifikasi *staged TP1 → Auto-BEP → TP2 → Runner* dan **Builder Fee otomatis masuk ke `0xdefBde7C8Fbf4b48f940566Cb5fC262347Fa089F`**.
   * Verifikasi **Isolasi Error** (1 user saldo habis tidak mengganggu eksekusi user kedua) & **Global Kill-Switch** dari panel `SUPER_ADMIN`.
2. Jalankan *24/7 Testnet Soak Test* minimal 14 hari sebelum mengaktifkan toggle `HYPERLIQUID_MAINNET` untuk publik global.
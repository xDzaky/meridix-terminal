# MERIDIX — Master Integration & Dashboard UI/UX Redesign Blueprint (Landing Page Integration + 6-Screen Forensic Fix + IP Protection)

**Document Version:** 13.0 (UI/UX & Routing Master Spec)\
**Target Repository:** `~/Desktop/rt-market` (`https://github.com/xDzaky/rt-market`, referensi commit `d9b46588e424f0e8719b825c75987a96910e8426`)\
**Source Landing Page File:** `~/Desktop/rt-market/docs/Meridix — Autonomous Non-Custodial Trading Engine for BTC & Gold.html`\
**Target AI Coding Agent:** **Gemini 4 Carbon**\
**Audit Basis:** Inspeksi visual langsung terhadap 6 *screenshot* dashboard Meridix saat ini (`Dashboard`, `My Bot & Wallet`, `Backtest Lab`, `Loss Autopsy`, `Macro & Archive`, `Admin Kill-Switch`) untuk diselaraskan 100% dengan sistem desain *landing page* bergaya `neon.com`. *(Catatan: Akses baca langsung ke diff GitHub commit `d9b46588` masih dibatasi di sesi ini, sehingga seluruh audit teknis dan visual bersumber langsung dari 6 screenshot runtime milikmu.)*

---

## 1. Complete URL & Routing Map: Menghubungkan Landing Page ke Aplikasi Meridix

Saat ini file *landing page* berada di `~/Desktop/rt-market/docs/Meridix — Autonomous Non-Custodial Trading Engine for BTC & Gold.html`. Pindahkan dan jadikan halaman **root (`/`)**, sementara seluruh aplikasi dashboard dipindahkan ke prefix **`/app`** (atau `/dashboard`).

### 1.1 Peta Routing Setiap Link & Tombol di Landing Page

| Elemen di Landing Page | Target URL / Route | Perilaku yang Wajib Diimplementasikan |
| :--- | :--- | :--- |
| **Logo `MERIDIX`** | `/` | Kembali ke bagian atas Landing Page. |
| **Navbar: `Platform`** | `/#engine` | *Smooth scroll* ke Section `01` (*Proprietary Core*). |
| **Navbar: `Execution`** | `/#execution` | *Smooth scroll* ke Section `02` (*Execution Audit*). |
| **Navbar: `Global Scale`** | `/#scale` | *Smooth scroll* ke Section `03` (*Global Meridian*). |
| **Navbar: `Security`** | `/#architecture` | *Smooth scroll* ke Section `04` (*Security & Non-Custodial*). |
| **Navbar: `Audit`** | `/#performance` | *Smooth scroll* ke Section `05` (*Audited Historical Replay*). |
| **Navbar: `Pricing`** | `/#pricing` | *Smooth scroll* ke Section `06` (*Transparent Hybrid Pricing*). |
| **Tombol `Paper Demo` / `Try Free Paper Mode` / `Start Free Demo`** | `/app?mode=paper` *(jika belum login → `/login?next=/app&mode=paper`)* | Membuka **Dashboard Meridix** langsung dalam mode **Paper / Demo Simulator** (`TRADER_FREE`) tanpa perlu connect wallet. |
| **Tombol `Launch App`** | `/app` *(jika belum login → `/login?next=/app`)* | Membuka **Dashboard Overview** Meridix; jika user sudah login/connect wallet, langsung masuk ke akunnya. |
| **Tombol `Connect Wallet` / `Activate Pro Bot` / `Connect Desk Wallet`** | `/app/wallet?plan=pro` *(atau `?plan=desk`)* | Langsung membuka halaman **My Bot & Wallet** pada **3-Step Non-Custodial Onboarding Wizard** (`Connect MetaMask → ApproveAgent → ApproveBuilderFee`) dan menyorot paket yang dipilih. |
| **Tombol `Request Access` (Institutional)** | `/app/contact?plan=institutional` *(atau modal kontak / Telegram official)* | Membuka formulir pengajuan akses *Institutional* yang mengirim notifikasi langsung ke Telegram Admin. |

### 1.2 Cara Memasang Landing Page ke Proyek `rt-market`

Gemini 4 Carbon wajib mengecek struktur frontend yang aktif di `rt-market`:

* **Jika proyek berjalan di FastAPI (Static / Jinja2 HTML):**
  1. Salin `docs/Meridix — Autonomous Non-Custodial Trading Engine for BTC & Gold.html` ke `src/api/static/landing.html` (ekstrak 2 gambar base64 menjadi `static/assets/hero-bg.jpg` dan `static/assets/meridian-globe.jpg` agar ukuran HTML turun dari `1.5 MB` menjadi `< 45 KB` dan *loading* instan!).
  2. Serve `GET /` → `landing.html`, `GET /app` (dan sub-routes `/app/*`) → aplikasi Dashboard Meridix, `GET /login` → halaman Login/Register (Email + SIWE).
  3. Ubah tombol CTA pada `landing.html` agar tombol **`Launch App`**, **`Connect Wallet`**, dan **`Try Free Paper Mode`** benar-benar melakukan navigasi ke `/app`, `/app/wallet`, dan `/app?mode=paper` (bukan hanya modal simulasi statis).
* **Jika proyek memakai Next.js (`apps/web/`):**
  1. Konversi `landing.html` menjadi `apps/web/app/page.tsx` + simpan 2 gambar ke `apps/web/public/images/hero-bg.jpg` & `meridian-globe.jpg`.
  2. Pindahkan dashboard ke `apps/web/app/app/page.tsx` (dengan layout sidebar bersama di `apps/web/app/app/layout.tsx`).
  3. Hubungkan tombol CTA memakai `<Link href="/app">` / `<Link href="/app/wallet">` dari `next/link`.

---

## 2. Audit Forensik 6 Screenshot Dashboard: 8 Bug Kritis yang Wajib Diperbaiki

Berdasarkan inspeksi langsung terhadap 6 *screenshot* dashboard (`image_5de1d2.jpg` s.d. `image_5f6c98.png`), berikut seluruh bug fungsional, data, chart, dan keamanan IP yang **harus dibereskan oleh Gemini 4 Carbon**:

| Bug ID | Lokasi Screenshot | Masalah Terlihat di Layar | Instruksi Perbaikan Eksak |
| :---: | :--- | :--- | :--- |
| **BUG-01** | Semua 6 Layar | Banner kuning: `BTC/USDT 15m feed stale (103m old > 30m limit)` dan sidebar `FEED: STALE / DEGRADED`, padahal di bawahnya `WS CONNECTED` (hijau). | Perbaiki *heartbeat & candle updater* WebSocket: setiap pesan WS/tick masuk wajib memperbarui `last_bar_updated_utc`. Jika WS tidak mengirim bar baru selama `> 45 detik`, jalankan otomatis **REST fallback poll** (Binance/Hyperliquid public klines) agar feed tidak pernah *stale* `103m` saat WS tersambung! |
| **BUG-02** | Dashboard (`image_5de1d2.jpg`) | Harga BTC tidak sinkron (`$51,229.08` di ticker atas vs `$51,193.10` di tabel & panel ATR), dan kolom `Current Price` XAU/USD di `Market Overview` tertulis teks **`LIVE`** bukan angka harga! | Buat **1 reactive store tunggal (`marketStore`)** untuk `XAU/USD` dan `BTC/USDT` yang memberi makan header ticker, tabel `Market Overview`, chart, dan panel ATR secara bersamaan. Render harga numerik (`$3,650.99`) pada kolom `Current Price` XAU/USD. |
| **BUG-03** | Chart Utama (`image_5de1d2.jpg`) | Chart terlalu penuh/berantakan (*cluttered*): terlalu banyak garis & teks indikator aktif bersamaan (`ADV OB`, `BSL/SSL`, `High VP POC`, `EMA 50/200`, `VWAP ±2σ`, `BB(20,2)`) dan **5 label harga kanan saling bertumpuk** (`52928.81` / `52610.25` / `51994.80` / `51428.48`). | 1\. Set tampilan **Default Clean Mode**: hanya `Candles + Volume + EMA 50/200 + Active Trade Entry/SL/TP`. Jadikan `SMC OB / BSL-SSL / VP / BB` **OFF by default** (bisa di-toggle user kapan saja).<br>2. Set `priceLineVisible: false` & `lastValueVisible: false` pada indikator sekunder (EMA, BB, VWAP bands) di TradingView Lightweight Charts—hanya tampilkan label sumbu Y untuk **Current Mark Price, Entry, SL, dan TP** agar nol tumpang tindih! |
| **BUG-04** | Semua 6 Layar | Judul halaman selalu bertuliskan **`Dashboard Overview`** meskipun user sedang di `My Bot & Wallet`, `Backtest Lab`, `Loss Autopsy`, `Macro & Archive`, atau `Admin Kill-Switch`. | Sinkronkan judul header secara dinamis mengikuti route aktif (`Dashboard Overview`, `My Bot & Non-Custodial Wallet`, `Backtest & Capital Lab`, `Loss Autopsy`, `Macro & News`, `Admin Command Center`). |
| **BUG-05** | Admin (`image_5f6c98.png`) | Di kartu `On-Chain Builder Fee Revenue`, alamat `0xdefBde7C8Fbf4b48f940566Cb5fC26...` **overflow/bocor keluar kotak** menabrak kartu `Total Registered Users` di sebelahnya. | Format alamat menjadi `0xdefBde7C...7Fa089F` dengan `truncate` + tombol kecil **Copy** di sebelahnya, dan tambahkan `min-w-0 overflow-hidden` pada setiap kartu grid. |
| **BUG-06** | My Bot & Wallet (`image_5e1e6a.png`) | Kolom **`Base Risk % per Trade`** default tertulis **`5.0`** (sangat berbahaya untuk *real money*!) dan dropdown strategi menampilkan nama internal `V21 Dual-Mode 2027 (M1 <15M -> M2 >=15M)`. | Ubah default `Base Risk %` menjadi **`1.0`** dengan *hard clamp* **`0.25% – 2.0%`** (tampilkan peringatan merah jika user mencoba menaikkan `> 2.0%`). Ganti label dropdown user biasa menjadi nama produk bersih: **`Meridix Adaptive Core`** & **`Meridix High-Precision Sniper`**. |
| **BUG-07** | Backtest Lab (`image_5e9a69.jpg`) | Daftar `Trade Ledger` dan `Deep Analysis History` memanjang sangat jauh ke bawah tanpa batas tinggi, membuat halaman melar tak nyaman di-scroll. | Bungkus `Trade Ledger` dan `Deep Analysis History` dalam panel `max-h-[460px] overflow-y-auto` dengan **`sticky top-0` table header** + *pagination* (`25` baris/halaman) + filter cepat (`All / Win / BEP / SL`). |
| **BUG-08** | **CRITICAL IP LEAK** (`image_5de1d2.jpg`, `image_5f2558.jpg`) | UI user biasa membocorkan nama strategi rahasia (`ICT_LIQ_HUNT_OB`, `4H_LT_SUPERTREND_MFI_EMA20`, `SCALPING • 5 EMA & 9 EMA`, `MOMENTUM • CCI (20)`, bobot `1.45x`, dll.). | **Terapkan RBAC IP Shield:** Sembunyikan 100% nama indikator/rumus internal dan tab `Persistent Knowledge` dari `TRADER_FREE` & `TRADER_PRO`. User biasa hanya melihat label bersih (`Liquidity Reversal`, `Trend Continuation`, `Regime Filter Active`). Pindahkan `Persistent Knowledge & Weight Archive` ke dalam tab **`/app/admin`** khusus `SUPER_ADMIN`! |

---

## 3. Unified Design System: Menyelaraskan Dashboard dengan Landing Page `Meridix`

Agar transisi dari **Landing Page (`/`)** ke **Dashboard (`/app`)** terasa seperti satu produk *fintech* kelas dunia (gaya `neon.com`), terapkan **100% Design Tokens yang identik**:

### 3.1 Color & Surface Tokens (Wajib Seragam di Seluruh Dashboard)

* **App Canvas Background:** `#050507` (Deep Obsidian — menggantikan abu-abu pudar)
* **Sidebar & Topbar Surface:** `#0A0B0E` (`border-white/10`, `backdrop-blur-md`)
* **Primary Card Surface:** `#111318` (`rounded-2xl`, `border border-[#1E222B]`, *hover* `border-[#00E599]/30`)
* **Inner Stat / Input Surface:** `#090B0E` (`rounded-xl`, `border border-white/10`, *focus* `border-[#00E599]`)
* **Primary Accent (Mint Emerald):** `#00E599` (tombol aktif, bullish candle, equity glow, status `LIVE`)
* **Danger / Bearish / SL:** `#F24E5E` (coral red, soft bg `rgba(242, 78, 94, 0.12)`)
* **Warning / BEP / Stale:** `#F59E0B` (amber, soft bg `rgba(245, 158, 11, 0.12)`)
* **Typography:** `Inter` (headings & UI, *crisp anti-aliased*) + `JetBrains Mono` dengan `font-variant-numeric: tabular-nums` khusus untuk harga, persentase, timestamp, dan tabel angka.

### 3.2 Layout & Spacing Rules (Anti-Clutter, Anti-Overflow)

1. **Fixed Left Sidebar (`240px` desktop, collapsible drawer di mobile):**
   * Header: Logo geometris **Meridix** (Mint `#00E599` globe-meridian icon, **bukan** ikon petir hijau biasa) + wordmark `MERIDIX`.
   * Menu Utama (bersih, dengan ikon Lucide `16px` konsisten):
     * `Dashboard` (`/app`)
     * `My Bot & Wallet` (`/app/wallet`, dengan pill status `ON/OFF`)
     * `Subscription` (`/app/billing` — untuk Hybrid Billing Plan!)
     * Group **`ANALYTICS`** (garis konektor vertikal tipis):
       * `Backtest Lab` (`/app/backtest`)
       * `Loss Autopsy` (`/app/autopsy`)
       * `Macro & Calendar` (`/app/macro`)
     * Group **`ADMIN`** *(hanya render jika `role === 'SUPER_ADMIN'`)*:
       * `Admin Command` (`/app/admin` — Kill-Switch, Revenue, & Internal Playbook Archive)
   * Sidebar Footer: Kartu ringkas status jaringan (`Hyperliquid Testnet · Builder 0.05%`, alamat `0xdefB...089F` dengan tombol copy) + **1 Combined Health Pill** (`LIVE · WS OK` hijau, atau `FEED STALE` merah — jangan tampilkan 2 badge kontradiktif `STALE` dan `WS CONNECTED` bersamaan!).
2. **Unified Top Utility Bar (`h-16`):**
   * Kiri: **Dynamic Page Title** (mis. `Dashboard Overview` / `My Bot & Wallet`).
   * Tengah: **Inline Live Asset Switcher Pills** (`XAU/USD $3,650.99` | `BTC/USDT $51,229.08`) dengan dot status live — klik pil langsung mengganti aset aktif di chart & panel sinyal!
   * Kanan: Tombol `PnL Calendar`, `Kill-Switch / Pause` pill, dan **User Profile + Role Chip** (`SUPER_ADMIN` / `TRADER_PRO` / `TRADER_FREE`).
   * *(Pindahkan kontrol `TF / Equity / Risk % / Apply` dan `Simulate Blackout` ke dalam toolbar kartu chart/simulator — jangan penuhi topbar global dengan input form!)*

---

## 4. Spesifikasi Redesign Per Halaman (Component-by-Component untuk Gemini 4 Carbon)

### Halaman 1 — `Dashboard Overview` (`/app`)

* **Baris 1 (12-Column Asymmetric Grid, `items-stretch`):**
  * **Kiri (8 kol) — `Live Market Chart`:**
    * Header toolbar 1 baris rapi: Asset + Timeframe pills (`15m`, `30m`, `1H`, `4H`, `1D`) + tombol `Overlays` (dropdown popover untuk `EMA 50/200`, `VWAP`, `BB`, `Zones` agar tidak memakan 2 baris tombol!) + tombol `Drawing Tools` (popover `Trendline / H-Line / Clear`).
    * Chart `lightweight-charts` tinggi `440px` bersih, nol tumpang tindih label Y-axis.
    * Bawah chart: strip maksimal 3 *Active / Recent Setup Chips* yang bisa diklik untuk zoom.
  * **Kanan (4 kol) — `Recent Executions`:**
    * Tinggi sejajar dengan kartu chart (`h-full flex flex-col`).
    * Setiap baris menampilkan: Aset & Arah (`BTC-PERP SHORT`), **Label Bersih non-rahasia** (`Liquidity Reversal` / `Trend Continuation`), Exit Tag (`WIN`, `BEP`, `SL`), dan PnL `%` kanan rata (`tabular-nums`).
* **Baris 2 (12-Column Grid):**
  * **Kiri (8 kol) — `Market Overview & Active Bots`:** Tabel rapi dengan kolom `Asset`, `Mark Price` (angka real, bukan `"LIVE"`), `24h %`, `Regime`, `Signal`, dan tombol Mint `#00E599` `Inspect / Trade`.
  * **Kanan (4 kol) — `Your Assets`:** Saldo besar + `% growth` + **Glowing Mint Equity Curve** (`#00E599` gradient fill).
* **Baris 3 (12-Column Grid) — `Signal Intelligence & Risk Firewall`:**
  * 3 kolom seimbang di dalam 1 kartu bersih: (1) **Confluence Score Bars** (label tingkat tinggi tanpa rumus rahasia untuk non-admin), (2) **ATR Risk & Firewall Status** (menampilkan `Execution Status`, `SL`, `TP1/BEP`, `Isolated Leverage`, dan alasan blokir jika `LOCKED`), (3) **Market Regime Brief** (dengan tombol `Run Deep Analysis`).

### Halaman 2 — `My Bot & Non-Custodial Wallet` (`/app/wallet`)

* 2 kolom sejajar (`grid-cols-1 lg:grid-cols-2 gap-6`):
  * **Kiri — `3-Step Non-Custodial Onboarding`:** Visual *stepper* (`1. Connect MetaMask/Rabby` → `2. Sign ApproveAgent (Trade-Only)` → `3. Sign ApproveBuilderFee 0.05%`) lengkap dengan status badge (`CONNECTED / SIGNED / APPROVED`) dan tombol *Connect Wallet* real (`wagmi` / `window.ethereum`) + opsi input manual untuk mode *local testnet*.
  * **Kanan — `24/7 Bot Configuration`:** Pilih Mode (`Meridix Adaptive Core` / `Meridix High-Precision Sniper`), toggle aset (`BTC-PERP`, `PAXG-PERP`), slider **`Base Risk %`** (default **`1.0%`**, range aman `0.25% – 2.0%`), **`Max Isolated Leverage`** (`1x – 10x`), **`Daily Loss Cap`** (`2.0%`), dan tombol Mint `Save & Activate Bot` (terkunci jika `TRADER_FREE` tanpa *Active Subscription*).

### Halaman 3 — `Backtest & Capital Lab` (`/app/backtest`)

* **Compact Filter Bar:** 2 baris input gelap seragam (`Asset`, `Timeframe`, `Date Range`, `Initial Capital IDR/USD`, `FX Rate`, `Risk %`, `Leverage`, tombol Mint `Run Backtest`).
* **KPI Strip (6 Kartu 1 Baris):** `Final Equity`, `Net Return / CAGR`, `Win/BEP Rate`, `Profit Factor / E[R]`, `Sharpe / Sortino`, `Max DD`.
* **Dual Charts (Sejajar `h-80`):** Kiri = `Equity Curve + Drawdown`, Kanan = `Historical Replay Chart` (label harga di *right-axis pills*, anti-tumpuk).
* **Scrollable Bottom Split (`max-h-[460px] overflow-y-auto`):** Kiri = `Yearly Breakdown`, Kanan = `Trade Ledger` dengan filter (`All / Win / BEP / SL`) + *pagination* (`25`/hal). Pindahkan `Deep Analysis History` ke tab/accordion di dalam kartu ini agar tidak memanjang ribuan piksel!

### Halaman 4 — `Loss Autopsy` (`/app/autopsy`)

* Pertahankan struktur 2 kolom bersih dari `image_5ee1e1.png`, samakan warna surface ke `#111318` + `#090B0E`, tambahkan **interactive hover tooltip** pada setiap titik di `MAE vs. MFE Scatter Plot` (menampilkan Trade ID, Entry Date, MAE, MFE, dan Exit Reason saat kursor diarahkan), dan sembunyikan detail parameter internal dari user non-admin.

### Halaman 5 — `Macro & Calendar` (`/app/macro`)

* Pertahankan grid 2×2 rapi (`Macro & On-Chain Snapshot`, `Filtered Real-Time Headlines` dengan link sumber yang bisa diklik, `48h High-Impact Blackout Calendar`, dan `24/7 Daemon Health`).
* **Pindahkan** blok `Persistent Knowledge, News & SL Self-Learning Archive` (yang memuat 12 playbook internal & bobot `1.45x`) keluar dari halaman user umum dan taruh di dalam **`/app/admin`**!

### Halaman 6 — `Admin Command Center` (`/app/admin` — Khusus `SUPER_ADMIN`)

* **Baris 1:** `Global Emergency Kill-Switch` (`EMERGENCY HALT ALL BOTS` coral `#F24E5E` + `RESUME ALL BOTS` mint `#00E599`) berdampingan dengan `Hybrid Revenue Dashboard` (**Subscription MRR** + **On-Chain Builder Fee** + alamat `0xdefBde7C...7Fa089F` terpotong rapi dengan tombol `Copy` — **nol overflow!**).
* **Baris 2:** `User & Subscription Manager` (daftar user, role, status `TRADER_PRO / FREE`, tombol cepat `Grant Pro Testnet`).
* **Baris 3:** `Internal Strategy Playbooks & Self-Learning Weights` (dipindahkan dari `Macro & Archive` ke sini agar 100% aman dari user luar).

---

## 5. Phased Execution Sprints untuk Gemini 4 Carbon

### Sprint 1 — Integrasi Landing Page `/` & Routing `/app` (Hari 1–2)

1. Ekstrak 2 gambar base64 dari `docs/Meridix — Autonomous Non-Custodial Trading Engine for BTC & Gold.html` ke folder static assets (`hero-bg.jpg` & `meridian-globe.jpg`) dan pasang Landing Page sebagai root route **`/`**.
2. Pindahkan Dashboard ke **`/app`** (dengan sub-routes `/app/wallet`, `/app/backtest`, `/app/autopsy`, `/app/macro`, `/app/admin`) dan hubungkan seluruh tombol CTA Landing Page sesuai tabel Bagian 1.1.
3. **Acceptance Criteria:** Membuka `/` menampilkan Landing Page Meridix `< 1s` load time; klik `Launch App` masuk `/app`, klik `Connect Wallet` masuk `/app/wallet`, klik `Paper Demo` masuk `/app?mode=paper`.

### Sprint 2 — P0 Data, Feed Stale & Chart Bug Fixes (Hari 3–4)

1. Perbaiki `BUG-01` (WS heartbeat + 15s REST fallback agar feed tidak pernah *stale* `103m`) dan `BUG-02` (1 *Single Source of Truth* untuk harga XAU/BTC di semua komponen; ganti teks `"LIVE"` di kolom harga XAU menjadi angka aktual).
2. Perbaiki `BUG-03` (default chart bersih tanpa tumpukan overlay + matikan `lastValueVisible` pada indikator sekunder agar label sumbu Y kanan tidak bertumpuk).
3. Perbaiki `BUG-04` (judul header dinamis per halaman), `BUG-05` (truncation + copy button alamat wallet di Admin), dan `BUG-06` (default `Base Risk % = 1.0%`, hard cap `2.0%`).

### Sprint 3 — Unified Neon Obsidian Redesign & RBAC IP Shield (Hari 5–7)

1. Terapkan palet seragam `#050507 / #0A0B0E / #111318 / #1E222B / #00E599 / #F24E5E` dan logo meridian **Meridix** di seluruh 6 halaman dashboard.
2. Terapkan **RBAC IP Shield (`BUG-08`)**: bersihkan seluruh nama strategi/indikator rahasia dari tampilan `TRADER_FREE`/`TRADER_PRO` dan pindahkan `Persistent Knowledge & Weights` ke `/app/admin`.
3. Terapkan `max-h-[460px] overflow-y-auto` + *pagination* pada `Backtest Lab` (`BUG-07`) dan *hover tooltip* pada `MAE vs MFE Scatter Plot`.
4. **Acceptance Criteria:** Seluruh 6 halaman lulus uji responsif `1280px–1920px` dan mobile `390px`, nol *text overflow*, nol tumpang tindih label chart, nol kebocoran nama indikator internal di akun non-admin, dan `pytest` lulus 100%.
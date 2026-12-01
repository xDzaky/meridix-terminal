# PRD & Technical Architecture Blueprint: Real-Time XAU (Gold) & BTC Market Signal Intelligence Engine

**Document Version:** 1.0\
**Target Audience:** AI Coding Agent (**Gemini 4 Carbon**) & Quantitative Engineering Team\
**Target Assets:** Spot Gold (`XAU/USD`, COMEX Futures `GC`) & Bitcoin (`BTC/USDT`, `BTC/USD` Spot & Perpetual Futures)\
**Primary Objective:** Membangun sistem analisis dan generator sinyal pasar *real-time* berbasis *multi-factor confluence* (News → Fundamental/On-Chain → Multi-Timeframe Trend → Volume/Order Flow → Technical Indicators → Foundation Model Forecasting → ATR Risk Management) dengan arsitektur *event-driven* siap produksi.

---

## 1. Executive Summary & Core Trading Philosophy

Sistem ini menerjemahkan alur kerja praktisi finansial lintas aset (*Gold & Crypto*) ke dalam arsitektur perangkat lunak deterministik dan *agentic*. Sistem tidak hanya menghitung indikator teknikal secara terisolasi, melainkan menggabungkan lima lapisan validasi secara berurutan sebelum menerbitkan sinyal (`STRONG_BUY`, `BUY`, `NEUTRAL`, `SELL`, `STRONG_SELL`) beserta level *entry*, *stop-loss*, *take-profit*, dan ukuran posisi (*position sizing*).

### Prinsip Operasional Inti

1. **Top-Down Multi-Timeframe Discipline:** Bias arah utama dikunci oleh *Higher Timeframe* (`1W`, `1D`), sementara eksekusi dan presisi *entry* dicari pada *Lower Timeframe* (`4H`, `1H`, `15m`). Khusus XAU/USD, bobot likuiditas tertinggi difokuskan pada sesi **London–New York Overlap (12:00–16:00 UTC)**. Khusus BTC, konfirmasi *multi-timeframe* dan filter *derivatives* wajib diterapkan untuk meredam *fakeout*.
2. **Minimalist High-Signal Indicator Rule:** Menghindari *indicator bloat* dengan prinsip **1 Trend Filter + 1 Momentum + 1 Volume/Volatility Confirmation** ditambah *overlay* spesifik aset (VWAP/COT untuk Gold; MVRV/Funding Rate/CVD untuk BTC).
3. **Macro & Event Blackout Protection:** Sinyal *entry* baru diblokir secara otomatis dalam jendela waktu *high-impact macro event* (FOMC, CPI, PCE, NFP) hingga volatilitas pasca-rilis terukur.
4. **Zero Look-Ahead Bias & Research-to-Live Parity:** Logika strategi yang diuji pada *backtest* harus identik 100% dengan kode yang berjalan pada *live signal engine*.
5. **Human-in-the-Loop / Signal-First Default:** Mode bawaan adalah **Signal & Alert Engine** (REST API, WebSocket, Dashboard, Telegram/Discord) dengan opsi modul eksekusi (*Paper/Live*) terpisah yang memerlukan otorisasi eksplisit.

---

## 2. System Architecture & Data Pipeline

Sistem dirancang menggunakan pola **Event-Driven Microservices / Modular Monorepo** yang memisahkan *hot path* (streaming harga & order flow berlatensi rendah) dari *warm/cold path* (data makro, on-chain, NLP berita, dan inferensi model AI).

### Lapisan Arsitektur (6-Layer Pipeline)

1. **Layer 1 — Real-Time & Scheduled Data Ingestion:**
   * **Hot Path (WebSocket / Sub-second):** Streaming OHLCV, *trade ticks*, dan L2 *order book* untuk BTC (via `cryptofeed` / `ccxt.pro`) dan XAU/USD (via `twelvedata-python` WebSocket atau MetaTrader 5 / broker feed).
   * **Warm Path (1m–15m Polling):** Derivatives BTC (Funding Rate, Open Interest, Liquidations), *real-time* RSS & News scrapers (Kitco, CoinDesk, The Block, Cointelegraph, FXStreet, Investing.com).
   * **Cold Path (Hourly / Daily / Weekly):** Data makro FRED (Real Yield, Fed Funds, CPI, PCE, M2, Fed Balance Sheet), CFTC COT mingguan, BTC Spot ETF Net Flows, dan *on-chain metrics* (MVRV, SOPR, Exchange Netflow).
2. **Layer 2 — Message Bus & Time-Series Feature Store:**
   * **Redis Streams / Pub-Sub:** Menyalurkan event *tick*, *closed bar*, dan *news alert* antar modul tanpa *blocking*.
   * **TimescaleDB (PostgreSQL) / DuckDB + Parquet:** Menyimpan histori OHLCV, *calculated features*, *order flow metrics*, dan *audit log* setiap sinyal yang diterbitkan.
3. **Layer 3 — Quantitative, Technical & ML Engine:**
   * **Streaming Indicators:** Perhitungan inkremental (tanpa hitung ulang seluruh array) via `ta-lib-python` (`talib.stream`) + custom NumPy/Polars untuk SuperTrend, Anchored VWAP, Volume Profile, dan CVD.
   * **Time-Series Foundation Model:** Inferensi zero-shot atau fine-tuned K-line forecasting dan prediksi volatilitas menggunakan **Kronos** (`shiyu-coder/Kronos`).
   * **Financial NLP Sentiment:** Klasifikasi sentimen berita real-time menggunakan **FinBERT** (`ProsusAI/finBERT`).
4. **Layer 4 — Multi-Agent Synthesis Layer (Gemini 4 Carbon):**
   * Mengadopsi pola multi-agen terstruktur dari **TradingAgents** (`tauricresearch/tradingagents`): **Macro Analyst**, **On-Chain/Flow Analyst**, **Technical Quant Analyst**, serta **Bull vs. Bear Debate Moderator** untuk menghasilkan narasi rasionalisasi terstruktur (JSON) dan memverifikasi anomali kualitatif yang tidak tertangkap rumus deterministik.
5. **Layer 5 — Risk Management & Portfolio Allocation:**
   * Penentuan *Stop-Loss* & *Take-Profit* berbasis ATR(14), *dynamic position sizing*, korelasi lintas aset XAU–BTC, dan optimasi alokasi risiko berbasis **skfolio** (Hierarchical Risk Parity / CVaR).
6. **Layer 6 — Delivery, Visualization & Execution Interface:**
   * **FastAPI Backend** (REST + WebSocket `/ws/signals`), **Telegram/Webhook Bot** untuk notifikasi sinyal real-time, serta adaptor opsional ke **NautilusTrader** atau **Freqtrade** untuk *backtesting* dan *paper/live execution*.

---

## 3. Complete Tech Stack Specification

| Layer | Teknologi Utama | Alternatif / Pendukung | Alasan Pemilihan |
| :--- | :--- | :--- | :--- |
| **Core Runtime** | Python 3.11+ (`uv` / `poetry`) | Rust (via PyO3 di NautilusTrader) | Ekosistem quant/ML terlengkap; Rust core menjaga latensi rendah dan *type safety*. |
| **Trading & Backtest Engine** | [NautilusTrader](https://github.com/nautechsystems/nautilus_trader) | [Freqtrade](https://github.com/freqtrade/freqtrade) (khusus BTC) | Paritas penuh antara *backtest* dan *live*, mendukung multi-asset (FX/Gold + Crypto). |
| **Real-Time Market Feeds** | [cryptofeed](https://github.com/bmoscon/cryptofeed), [ccxt](https://github.com/orgs/ccxt/repositories), [twelvedata-python](https://github.com/twelvedata/twelvedata-python) | MetaTrader 5 Python API / OANDA v20 | Normalisasi WebSocket untuk L2 book, taker trades (CVD), funding rate, dan spot XAU/USD. |
| **Technical Analysis Engine** | [TA-Lib Python](https://github.com/ta-lib/ta-lib-python) (`0.6+`), Polars, NumPy | Pandas TA | `talib.stream` mendukung pembaruan 1-bar secara *real-time* dan melepas GIL untuk konkurensi. |
| **Macro & COT Data** | [fredapi](https://github.com/mortada/fredapi), [cftc-cot](https://github.com/Mcamin/cftc-cot) | [OpenBB ODP](https://github.com/openbq-org/OpenBB) | Akses langsung ke seri FRED/ALFRED (*point-in-time*) dan arsip ZIP CFTC COT in-memory. |
| **AI / ML & NLP** | [Kronos](https://github.com/shiyu-coder/Kronos), [FinBERT](https://github.com/ProsusAI/finBERT), PyTorch | LightGBM, scikit-learn ([Qlib](https://github.com/microsoft/qlib)) | Foundation model khusus candlestick K-line + NLP finansial terkalibrasi. |
| **Agentic Orchestration** | **Gemini 4 Carbon** (pola [TradingAgents](https://github.com/tauricresearch/tradingagents)) | [Vibe-Trading](https://github.com/HKUDS/Vibe-Trading) (`>= 0.1.7`) | Sintesis riset multi-perspektif (Macro, Quant, Risk, Bull/Bear) dengan output JSON ketat. |
| **Portfolio & Risk Engine** | [skfolio](https://github.com/skfolio/skfolio) | [gs-quant](https://github.com/goldmansachs/gs-quant) | Estimasi risiko CVaR, HRP, *regime-adjusted covariance* berbasis API `scikit-learn`. |
| **Message Broker & Cache** | Redis 7+ (Streams & Pub/Sub) | NATS / Redpanda | Latensi sub-milidetik untuk distribusi *ticks*, *bars*, dan *signal events*. |
| **Time-Series & Analytics DB** | TimescaleDB (PostgreSQL 16) | DuckDB + Apache Parquet | Kompresi *time-series* otomatis + query SQL analitik cepat untuk *backfill* historis. |
| **API & Frontend UI** | FastAPI + Pydantic v2 + WebSockets | Next.js + TradingView Lightweight Charts | Kontrak data ketat (*strict typing*) dan streaming sinyal langsung ke klien/bot. |
| **Container & Ops** | Docker + Docker Compose | Prometheus + Grafana | Reproduksibilitas penuh di lingkungan Linux/server maupun lokal. |

---

## 4. Repository & Code-Extraction Matrix (Clone & Logic Map)

Bagian ini memetakan **11 repositori referensi dari riset Anda** ditambah **10 repositori tambahan hasil riset** agar **Gemini 4 Carbon** tahu persis repositori mana yang harus di-*install* sebagai dependensi, mana yang harus di-*clone* untuk diadaptasi logikanya, dan peringatan keamanan/lisensi yang wajib dipatuhi.

### A. Repositori Referensi Utama (Dari Riset Pengguna)

| Repositori & URL | Cara Integrasi | Logic / Modul Spesifik yang Diambil | Peran dalam Proyek |
| :--- | :--- | :--- | :--- |
| [nautechsystems/nautilus_trader](https://github.com/nautechsystems/nautilus_trader) | `pip install nautilus_trader` (prebuilt wheel) | Event-driven `TradingNode`, `Strategy`, `BacktestEngine`, `MessageBus`, `Cache`, venue adapters (Binance, Bybit, Interactive Brokers/FX). | **Core Engine** untuk simulasi deterministik, *live streaming*, dan paritas *backtest-to-live*. |
| [shiyu-coder/Kronos](https://github.com/shiyu-coder/Kronos) ([Paper](https://arxiv.org/pdf/2508.02739)) | `git clone` ke `vendor/kronos` | K-line tokenizer & autoregressive foundation model pre-trained pada 12B+ K-line dari 45+ bursa; skrip *zero-shot forecasting* harga & volatilitas + *fine-tuning*. | **Predictive ML Layer** untuk proyeksi arah & volatilitas XAU/BTC pada timeframe `1H`/`4H`/`1D`. |
| [skfolio/skfolio](https://github.com/skfolio/skfolio) | `pip install skfolio` | `MeanRisk(risk_measure=RiskMeasure.CVAR)`, `HierarchicalRiskParity`, `RiskBudgeting`, `Regime-Adjusted EWMA Covariance`, `VineCopula` stress-testing. | **Risk & Allocation Module** untuk menyeimbangkan bobot risiko lintas XAU dan BTC. |
| [freqtrade/freqtrade](https://github.com/freqtrade/freqtrade) | `git clone` (referensi pola) / opsional untuk BTC bot | Struktur kelas `IStrategy` (`populate_indicators`, `populate_entry_trend`, `populate_exit_trend`), modul notifikasi Telegram, *trailing stop*, dan konsep *retraining* FreqAI. | **Blueprint Strategi & Alerting** khususnya untuk struktur sinyal dan notifikasi Telegram real-time. |
| [microsoft/qlib](https://github.com/microsoft/qlib) | `git clone` (ambil modul alpha & evaluator) | Definisi *Alpha158/Alpha360* expression engine, pipeline evaluasi RankIC / ICIR, dan pencegahan *data leakage* saat *rolling window backtest*. | **Factor Research & Validation** untuk menguji daya prediksi faktor teknikal + on-chain. |
| [stefan-jansen/machine-learning-for-trading](https://github.com/stefan-jansen/machine-learning-for-trading) | `git clone` (referensi algoritma) | *Feature engineering* (fractional differentiation, volatility-adjusted returns), *purged K-fold cross-validation*, dan pipeline NLP finansial. | **Quantitative Feature Engineering Reference** untuk memastikan fitur ML stasioner dan bebas *overfitting*. |
| [goldmansachs/gs-quant](https://github.com/goldmansachs/gs-quant) | `pip install gs-quant` (modul `timeseries` open-source) | Fungsi statistik *time-series* (`gs_quant.timeseries.econometrics`, `volatility`, `returns`, `sharpe_ratio`, `max_drawdown`, *rolling correlation*). | **Analytics Utilities** untuk metrik kinerja, korelasi XAU–BTC, dan *realized volatility*. |
| [hummingbot/hummingbot](https://github.com/hummingbot/hummingbot) | `git clone` (referensi konektor & order book) | Logika *order book imbalance*, *mid-price/spread tracking*, dan pola konektor multi-bursa CEX/DEX. | **Microstructure & Order Flow Reference** untuk menganalisis kedalaman likuiditas BTC. |
| [HKUDS/Vibe-Trading](https://github.com/HKUDS/Vibe-Trading) | `git clone` (**WAJIB versi >= 0.1.7**) | Pola *personal trading agent* & *tool-calling* percakapan untuk riset strategi interaktif. **Catatan Keamanan:** Versi `< 0.1.7` memiliki celah *path traversal* ([CVE-2026-114106](https://github.com/advisories/GHSA-c5xj-9gp4-c84p)); selalu isolasi *file-read tools* di dalam sandbox. | **Interactive Agent UX Reference** untuk antarmuka percakapan agen trading personal. |
| [cantaro86/Financial-Models-Numerical-Methods](https://github.com/cantaro86/Financial-Models-Numerical-Methods) | `git clone` (referensi matematis) | Estimasi proses stokastik, *mean-reversion* (Ornstein-Uhlenbeck), *jump-diffusion*, dan model volatilitas GARCH/Heston. | **Regime & Volatility Modeling** untuk mendeteksi rezim *trending* vs *mean-reverting*. |
| [wilsonfreitas/awesome-quant](https://github.com/wilsonfreitas/awesome-quant) | Referensi direktori (tidak perlu di-clone) | Kurasi pustaka *quant* Python/Rust tambahan bila dibutuhkan ekspansi instrumen. | **Knowledge Directory** untuk referensi pustaka eksternal. |

### B. Repositori Tambahan Hasil Riset (Wajib untuk Real-Time XAU & BTC)

| Repositori & URL | Cara Integrasi | Logic / Modul Spesifik yang Diambil | Peran dalam Proyek |
| :--- | :--- | :--- | :--- |
| [bmoscon/cryptofeed](https://github.com/bmoscon/cryptofeed) | `pip install cryptofeed` | `FeedHandler` async WebSocket untuk channel `TRADES` (memisahkan *taker buy/sell* untuk **CVD**), `L2_BOOK`, `FUNDING`, `OPEN_INTEREST`, `LIQUIDATIONS`, dan `CANDLES` di Binance Futures, Bybit, OKX, Coinbase. | **BTC Real-Time Order Flow & Derivatives Feed**. |
| [ccxt/ccxt](https://github.com/orgs/ccxt/repositories) | `pip install ccxt` | Unified REST/WebSocket client untuk 100+ bursa kripto (fetch OHLCV historis backfill, funding rate history, open interest). | **BTC Historical Backfill & Multi-Exchange Connector**. |
| [twelvedata/twelvedata-python](https://github.com/twelvedata/twelvedata-python) | `pip install "twelvedata[pandas,websocket-client]"` | Client REST + WebSocket real-time untuk `XAU/USD`, indeks USD, dan pasangan forex lintas timeframe (`1min` s.d. `1week`). | **XAU/USD Real-Time Price & OHLCV Feed** (alternatif non-Windows untuk MT5). |
| [ta-lib/ta-lib-python](https://github.com/ta-lib/ta-lib-python) | `pip install TA-Lib` | Indikator standar industri (EMA, SMA, RSI, MACD, BBANDS, ATR, OBV) dengan **Streaming API** (`talib.stream.*`) dan dukungan Polars/NumPy + `UNSTABLE_AUTO_PREC_4`. | **Low-Latency Technical Indicator Engine**. |
| [mortada/fredapi](https://github.com/mortada/fredapi) | `pip install fredapi` | Wrapper Python untuk FRED & ALFRED (*point-in-time vintage data* agar *backtest* makro tidak terkena bias revisi data). | **XAU & BTC Macro Liquidity Ingestion** (Real Yields, Fed Funds, CPI, PCE, M2, WALCL). |
| [Mcamin/cftc-cot](https://github.com/Mcamin/cftc-cot) | `git clone` / `pip install` | `cot_download_year()` untuk mengunduh arsip ZIP resmi CFTC secara *in-memory* (`disaggregated_fut` untuk Gold COMEX, `traders_in_financial_futures_fut` untuk CME BTC). | **Weekly Institutional Positioning (COT) Engine**. |
| [ProsusAI/finBERT](https://github.com/ProsusAI/finBERT) ([Model Card](https://huggingface.co/ProsusAI/finbert/blob/main/README.md)) | `transformers.pipeline("text-classification", model="ProsusAI/finbert")` | Skor probabilitas 3 kelas (`positive`, `negative`, `neutral`) khusus teks finansial. **Catatan Lisensi:** Bobot model berlisensi `CC BY-NC-SA 4.0` (non-komersial); untuk penggunaan komersial, ganti dengan LLM API (Gemini) atau model berlisensi Apache-2.0. | **Financial News Sentiment Scoring Engine**. |
| [Angel-Varela/FinBERT_Real-Time-News-Scrapping](https://github.com/Angel-Varela/FinBERT_Real-Time-News-Scrapping) | `git clone` (ambil pola scraper XAU/USD) | Referensi scraper berita real-time khusus **XAU/USD** (Investing.com, Benzinga) yang langsung dihubungkan ke pipeline FinBERT. | **Blueprint Real-Time Gold News Pipeline**. |
| [tauricresearch/tradingagents](https://github.com/tauricresearch/tradingagents) | `git clone` (adaptasi arsitektur multi-agen) | Pola pemisahan agen spesialis (Macro Strategy, Quant Research, Risk Analysis) + mekanisme *Bull/Bear debate* sebelum keputusan sinyal akhir. | **Agentic Synthesis Blueprint** untuk Gemini 4 Carbon. |
| [openbq-org/OpenBB](https://github.com/openbq-org/OpenBB) | `pip install openbb` (opsional ODP FastAPI backend) | Server Open Data Platform (`openbb-api`) yang menyatukan kalender ekonomi, data makro, dan komoditas dalam satu REST interface untuk AI agent. | **Unified Macro & Calendar Gateway (Opsional)**. |

---

## 5. Data Ingestion & Feed Specifications (XAU vs. BTC)

### 5.1 Sumber Data Spesifik XAU (Gold)

1. **Real-Time Price & OHLCV (`1m`, `15m`, `1H`, `4H`, `1D`, `1W`):**
   * Primary: [Twelve Data Python WebSocket](https://github.com/twelvedata/twelvedata-python) (`symbol="XAU/USD"`) atau MetaTrader 5 Python bridge (jika berjalan di Windows/Wine dengan akun broker COMEX/CFD).
   * Reference Proxy Futures: COMEX Gold (`GC=F`) untuk memantau *volume* dan *open interest* futures.
2. **Macro Fundamental (via [fredapi](https://github.com/mortada/fredapi) — gratis dengan FRED API Key):**
   * `DFII10`: 10-Year Treasury Inflation-Indexed Security (Real Yield — driver paling dominan untuk XAU, berkorelasi negatif kuat).
   * `DTWEXBGS`: Nominal Broad U.S. Dollar Index (proksi kekuatan USD/DXY harian).
   * `FEDFUNDS` / `DFF`: Effective Federal Funds Rate (dilengkapi pantauan probabilitas [CME FedWatch Tool](https://www.cmegroup.com/markets/interest-rates/cme-fedwatch-tool.html)).
   * `CPIAUCSL` & `PCEPI`: Inflasi CPI & PCE AS.
   * `T10YIE`: 10-Year Breakeven Inflation Rate.
3. **Institutional Positioning (Weekly — setiap Jumat 19:30 UTC):**
   * [CFTC Commitment of Traders](https://www.cftc.gov/MarketReports/CommitmentsofTraders/index.htm) via [Mcamin/cftc-cot](https://github.com/Mcamin/cftc-cot) (`cot_report_type="disaggregated_fut"`, filter `GOLD - COMMODITY EXCHANGE INC.`). Ekstrak `M_Money_Positions_Long_All`, `M_Money_Positions_Short_All`, dan `Open_Interest_All`.
   * Konteks struktural (pembelian bank sentral & permintaan fisik Asia): pantauan berkala [World Gold Council Goldhub](https://www.gold.org/goldhub).
4. **News & Economic Calendar:**
   * RSS & Scraper: [Kitco News](https://www.kitco.com/news/), [FXStreet](https://www.fxstreet.com/), [TradingView News](https://www.tradingview.com/news/), dan [Investing.com Economic Calendar](https://www.investing.com/economic-calendar/) (filter event `High Impact` USD: FOMC, CPI, Core PCE, NFP, GDP, Powell Speech).

### 5.2 Sumber Data Spesifik BTC (Bitcoin)

1. **Real-Time Spot & Perpetual Futures (`1m`, `15m`, `1H`, `4H`, `1D`, `1W`):**
   * Primary Streaming: [cryptofeed](https://github.com/bmoscon/cryptofeed) terhubung ke Binance Spot (`BTC-USDT`), Binance Futures (`BTC-USDT-PERP`), Bybit, dan Coinbase (`BTC-USD`) untuk mengambil `TRADES` (dengan flag *taker side*), `L2_BOOK`, `FUNDING`, `OPEN_INTEREST`, dan `LIQUIDATIONS`.
   * Historical Backfill: [ccxt](https://github.com/orgs/ccxt/repositories) (`fetch_ohlcv`, `fetch_funding_rate_history`, `fetch_open_interest_history`).
2. **On-Chain & Institutional Flows:**
   * [CryptoQuant API](https://cryptoquant.com/) (`/v1/btc/exchange-flows/reserve`, `/v1/btc/exchange-flows/netflow`, MVRV, SOPR) — [dokumentasi integrasi Python](https://cryptoquant.com/blog/6b00264669f4771eacc5f38f-How-to-Pull-CryptoQuant-On-Chain-Data-Into-Your-AI-Workflows-Python-Tutorial).
   * Alternatif / pelengkap: [Glassnode](https://glassnode.com/), [CoinGlass](https://www.coinglass.com/) (aggregated OI, funding heatmap, liquidation levels), [LookIntoBitcoin](https://lookintobitcoin.com/), dan [Dune Analytics](https://dune.com/) (query publik untuk Spot BTC ETF Net Inflows/Outflows).
3. **Macro Liquidity (via [fredapi](https://github.com/mortada/fredapi)):**
   * `WALCL`: Federal Reserve Total Assets (Fed Balance Sheet).
   * `M2SL`: US M2 Money Supply.
   * `RRPONTSYD` & `WTREGEN`: Reverse Repo & Treasury General Account (TGA) untuk menghitung **Net USD Liquidity**:

     $$
     \text{NetLiquidity}_t = \text{WALCL}_t - \text{WTREGEN}_t - \text{RRPONTSYD}_t
     $$
4. **Crypto News Feeds:**
   * RSS Aggregator: [CoinDesk](https://www.coindesk.com/), [The Block](https://www.theblock.co/), [Cointelegraph](https://cointelegraph.com/), [Bitcoin Magazine](https://bitcoinmagazine.com/).

---

## 6. Mathematical Formulations & Quantitative Signal Logic

Semua sub-skor dinormalisasi ke rentang terstandar $[-1.0, +1.0]$ (di mana $+1.0$ = *max bullish*, $-1.0$ = *max bearish*, $0.0$ = *neutral*) sebelum digabungkan menjadi **Composite Signal Score** $S_{\text{total}} \in [-100, +100]$.

Menggunakan **EMA 50 & EMA 200** pada timeframe tinggi (`1W`, `1D`) dan **SuperTrend(10, 3)** pada timeframe taktis (`4H`, `1H`):

1. **Higher Timeframe EMA Alignment ($B_{\text{HTF}}$):** Untuk setiap timeframe $\tau \in \{\text{1W}, \text{1D}\}$:

   $$
   b_{\tau} = \begin{cases} +1.0 & \text{jika } C_t > \text{EMA}_{50} > \text{EMA}_{200} \\ +0.5 & \text{jika } C_t > \text{EMA}_{200} \text{ dan } \text{EMA}_{50} \le \text{EMA}_{200} \\ -0.5 & \text{jika } C_t < \text{EMA}_{200} \text{ dan } \text{EMA}_{50} \ge \text{EMA}_{200} \\ -1.0 & \text{jika } C_t < \text{EMA}_{50} < \text{EMA}_{200} \end{cases}
   $$

   $$
   B_{\text{HTF}} = 0.4 \cdot b_{\text{1W}} + 0.6 \cdot b_{\text{1D}}
   $$

2. **SuperTrend(10, 3) pada `4H` ($ST_{\text{4H}}$):**

   $$
   \text{HL2}_t = \frac{H_t + L_t}{2}, \quad \text{Upper}_t = \text{HL2}_t + 3 \cdot \text{ATR}_{14, t}, \quad \text{Lower}_t = \text{HL2}_t - 3 \cdot \text{ATR}_{14, t}
   $$

   (dengan periode ATR = 10 untuk SuperTrend standar `10, 3`). Nilai $ST_{\text{4H}} = +1$ jika harga di atas garis SuperTrend (*uptrend*), dan $-1$ jika di bawah (*downtrend*).

3. **Gabungan Trend Score:**

   $$
   S_{\text{trend}} = 0.65 \cdot B_{\text{HTF}} + 0.35 \cdot ST_{\text{4H}}
   $$

Menggunakan **RSI(14)** dan **MACD(12, 26, 9)** pada timeframe eksekusi (`1H` / `4H`):

1. **Normalized RSI Momentum ($m_{\text{RSI}}$):**

   $$
   m_{\text{RSI}} = \text{clip}\left(\frac{\text{RSI}_{14} - 50}{25}, -1, 1\right)
   $$

   *Penalti Mean-Reversion / Overextension:* Jika $\text{RSI}_{14} > 75$ saat sinyal *long* (atau $< 25$ saat *short*), kurangi skor momentum sebesar $0.3$ kecuali terjadi *volatility breakout* yang dikonfirmasi volume.
2. **MACD Histogram Acceleration ($m_{\text{MACD}}$):**

   $$
   \text{Hist}_t = \text{MACD}_t - \text{Signal}_t, \quad m_{\text{MACD}} = \tanh\left(\frac{\text{Hist}_t}{\text{ATR}_{14, t} \cdot k}\right)
   $$

   dengan faktor skala $k = 0.25$ agar sebanding lintas harga XAU dan BTC.
3. **Divergence Bonus ($d_{\text{div}} \in \{-0.25, 0, +0.25\}$):** Deteksi otomatis *pivot swing* 5-bar: *Bullish divergence* ($L_{\text{curr}} < L_{\text{prev}}$ sementara $\text{RSI}_{\text{curr}} > \text{RSI}_{\text{prev}}$) memberi $+0.25$; *Bearish divergence* memberi $-0.25$.
4. **Gabungan Momentum Score:**

   $$
   S_{\text{mom}} = \text{clip}\left(0.45 \cdot m_{\text{RSI}} + 0.40 \cdot m_{\text{MACD}} + d_{\text{div}}, -1, 1\right)
   $$

Menggunakan **Bollinger Bands(20, 2)**, **Keltner Channels(20, 1.5)** (khususnya kuat di Gold), dan **ATR(14)**:

* **TTM Squeeze Detection:**

  $$
  \text{SqueezeOn}_t = \mathbb{I}\Big(\text{BB}_{\text{upper}} < \text{KC}_{\text{upper}} \;\land\; \text{BB}_{\text{lower}} > \text{KC}_{\text{lower}}\Big)
  $$
* **Bandwidth Percentile:** $\text{BBW}_t = \frac{\text{BB}_{\text{upper}} - \text{BB}_{\text{lower}}}{\text{SMA}_{20}}$.
* Ketika $\text{SqueezeOn}$ baru saja lepas (`SqueezeOn[t-1] == True` dan `SqueezeOn[t] == False`), berikan *multiplier* konfirmasi arah $+1.2\times$ pada skor momentum (*squeeze expansion breakout*).

#### Untuk Gold (XAU/USD):

1. **Anchored VWAP (Session / Weekly Open):**

   $$
   \text{VWAP}_t = \frac{\sum_{i=t_0}^{t} P_{\text{typ}, i} \cdot V_i}{\sum_{i=t_0}^{t} V_i}, \quad P_{\text{typ}, i} = \frac{H_i + L_i + C_i}{3}
   $$

   Skor posisi terhadap VWAP: $v_{\text{vwap}} = \tanh\left(\frac{C_t - \text{VWAP}_t}{\text{ATR}_{14, t}}\right)$.
2. **OBV Trend Slope & Volume Profile (POC/VAH/VAL):** Konfirmasi apakah harga menembus *Value Area High (VAH)* / *Value Area Low (VAL)* dengan volume relatif $\text{RVOL}_t = \frac{V_t}{\text{SMA}_{20}(V)} > 1.3$.

   $$
   S_{\text{flow, XAU}} = \text{clip}\left(0.5 \cdot v_{\text{vwap}} + 0.3 \cdot \text{sign}(\Delta \text{OBV}_{10}) \cdot \min(\text{RVOL}_t / 1.5, 1) + 0.2 \cdot v_{\text{VP}}, -1, 1\right)
   $$

#### Untuk Bitcoin (BTC):

1. **Cumulative Volume Delta (CVD) dari *taker-side trades* (`cryptofeed`):**

   $$
   \text{CVD}_t = \text{CVD}_{t-1} + \left(V_{\text{taker\_buy}, t} - V_{\text{taker\_sell}, t}\right)
   $$

   Hitung Z-score kemiringan CVD 24-jam ($z_{\text{CVD}}$) dan bandingkan dengan perubahan harga (deteksi *absorption* / *CVD divergence*).
2. **Funding Rate & Open Interest Crowding Filter:**

   $$
   z_{\text{FR}} = \frac{\text{FR}_t - \mu_{\text{FR}, 30d}}{\sigma_{\text{FR}, 30d}}
   $$

   Jika $z_{\text{FR}} > +2.0$ (pasar terlalu *crowded long*), berikan penalti kontrarian pada sinyal *long* (risiko *long squeeze*).
3. **Spot vs. Futures Ratio & OI Delta:** Rally sehat ditandai oleh $\Delta P > 0 \;\land\; \Delta \text{CVD}_{\text{spot}} > 0 \;\land\; \Delta \text{OI} > 0$ dengan funding moderat ($|z_{\text{FR}}| < 1.5$).

   $$
   S_{\text{flow, BTC}} = \text{clip}\left(0.45 \cdot \tanh(z_{\text{CVD}}) + 0.35 \cdot s_{\text{OI\_price}} - 0.20 \cdot \text{clip}(z_{\text{FR}}/3, -1, 1), -1, 1\right)
   $$

#### Untuk Gold (XAU/USD):

* **Real Yield Momentum:** $\Delta r_{20} = \text{DFII10}_t - \text{DFII10}_{t-20}$. Penurunan *real yield* bersifat *bullish* untuk emas: $f_{\text{ry}} = -\tanh(\Delta r_{20} / 0.20)$.
* **USD Strength (DXY/DTWEXBGS):** $f_{\text{usd}} = -\tanh(\text{ROC}_{20}(\text{USD}) / 0.02)$.
* **CFTC COT Managed Money Percentile (52-week):**

  $$
  \text{COT\_Index}_t = \frac{\text{NetPos}_t - \min_{52w}(\text{NetPos})}{\max_{52w}(\text{NetPos}) - \min_{52w}(\text{NetPos})} \in [0, 1]
  $$

  Konversi ke $[-1, +1]$ dengan proteksi ekstrem (*crowded* jika $> 0.90$).
* **Gabungan:** $S_{\text{fund, XAU}} = 0.45 \cdot f_{\text{ry}} + 0.35 \cdot f_{\text{usd}} + 0.20 \cdot f_{\text{cot}}$.

#### Untuk Bitcoin (BTC):

* **Spot ETF Net Flow Momentum (5-day sum Z-score):** $f_{\text{etf}} = \tanh(z_{\text{ETF\_5d}} / 2)$.
* **On-Chain Valuation & Exchange Netflow:**
  * *MVRV Z-Score:* Zona akumulasi ($< 1.0 \implies +0.8$), zona netral ($1.0\text{–}3.5 \implies 0.0$), zona distribusi/overheated ($> 5.0 \implies -0.8$).
  * *Exchange Netflow (7-day):* Arus keluar dari bursa (*negative netflow*) bersifat *bullish* ($f_{\text{ex}} = -\tanh(z_{\text{netflow}} / 2)$).
* **Global / US Net Liquidity Momentum:** $f_{\text{liq}} = \tanh(\text{ROC}_{28}(\text{NetLiquidity}) / 0.03)$.
* **Gabungan:** $S_{\text{fund, BTC}} = 0.35 \cdot f_{\text{etf}} + 0.25 \cdot f_{\text{ex}} + 0.20 \cdot f_{\text{mvrv}} + 0.20 \cdot f_{\text{liq}}$.

Setiap berita yang relevan dengan XAU atau BTC diberi skor oleh **FinBERT** (`ProsusAI/finbert`):

$$
s_i = P_i(\text{positive}) - P_i(\text{negative}) \in [-1, +1]
$$

Skor sentimen agregat menggunakan *exponential time decay* dengan *half-life* $\lambda = 6$ jam:

$$
S_{\text{news}}(t) = \frac{\sum_{i} s_i \cdot w_{\text{source}, i} \cdot e^{-\ln(2) \cdot (t - t_i) / 6}}{\sum_{i} w_{\text{source}, i} \cdot e^{-\ln(2) \cdot (t - t_i) / 6}}
$$

**Event Blackout Rule (Hard Gate):** Jika ada jadwal rilis makro berstatus `HIGH_IMPACT` (FOMC, CPI, Core PCE, NFP) dalam rentang $[t_{\text{event}} - 30\text{m},\; t_{\text{event}} + 15\text{m}]$, sistem mengaktifkan `BLACKOUT_MODE = True` dan memblokir penerbitan sinyal *entry* baru.

Menggunakan model K-line pre-trained [Kronos](https://github.com/shiyu-coder/Kronos) dengan *context window* $L = 256$ bar terakhir (`1H` atau `4H`) untuk memprediksi distribusi $H = 12$ bar ke depan ($\hat{C}_{t+H}$ dan prediksi volatilitas $\hat{\sigma}_{t+H}$):

$$
S_{\text{kronos}} = \tanh\left(\frac{\hat{C}_{t+H} - C_t}{1.5 \cdot \text{ATR}_{14, t}}\right)
$$

### 6.8 Composite Signal Score & Entry Gating Rules

$$
S_{\text{total}} = 100 \times \Big( w_1 S_{\text{trend}} + w_2 S_{\text{fund}} + w_3 S_{\text{flow}} + w_4 S_{\text{mom}} + w_5 S_{\text{kronos}} + w_6 S_{\text{news}} \Big)
$$

| Komponen | Bobot XAU (Gold) | Bobot BTC (Bitcoin) | Catatan Kalibrasi |
| :--- | :---: | :---: | :--- |
| $S_{\text{trend}}$ (HTF EMA + SuperTrend) | `0.25` | `0.22` | Penjaga bias arah utama. |
| $S_{\text{fund}}$ (Macro/COT vs On-Chain/ETF) | `0.25` | `0.23` | Driver struktural menengah-panjang. |
| $S_{\text{flow}}$ (VWAP/VP vs CVD/OI/FR) | `0.18` | `0.23` | Partisipasi institusional & deteksi *fakeout*. |
| $S_{\text{mom}}$ (RSI + MACD + Div) | `0.12` | `0.12` | Presisi *timing* masuk. |
| $S_{\text{kronos}}$ (K-Line Foundation Model) | `0.10` | `0.12` | Proyeksi pola non-linear jangka pendek. |
| $S_{\text{news}}$ (FinBERT Decayed Sentiment) | `0.10` | `0.08` | Katalis berita & sentimen *intraday*. |

**Klasifikasi Sinyal & Hard Gates:**

* `STRONG_BUY`: $S_{\text{total}} \ge +60$ **AND** $B_{\text{HTF}} > 0$ **AND** `BLACKOUT_MODE == False`.
* `BUY`: $+35 \le S_{\text{total}} < +60$ **AND** $B_{\text{HTF}} \ge 0$ **AND** `BLACKOUT_MODE == False`.
* `NEUTRAL`: $-35 < S_{\text{total}} < +35$ (atau `BLACKOUT_MODE == True`).
* `SELL`: $-60 < S_{\text{total}} \le -35$ **AND** $B_{\text{HTF}} \le 0$ **AND** `BLACKOUT_MODE == False`.
* `STRONG_SELL`: $S_{\text{total}} \le -60$ **AND** $B_{\text{HTF}} < 0$ **AND** `BLACKOUT_MODE == False`.

### 6.9 ATR-Based Risk Management & Position Sizing

Setiap sinyal aktif (`BUY`/`SELL`) wajib menghitung level eksekusi dan risiko secara otomatis:

* **Stop-Loss Distance:**
  * XAU/USD: $d_{\text{SL}} = 1.5 \cdot \text{ATR}_{14, \text{H1}}$ (atau $2.0 \cdot \text{ATR}$ saat volatilitas sesi NY tinggi).
  * BTC/USDT: $d_{\text{SL}} = 2.0 \cdot \text{ATR}_{14, \text{H1}}$ (memperhitungkan *wick* volatilitas kripto).
* **Take-Profit Ladder (Minimum R:R $\ge 1:2$):**
  * `TP1`: $1.5 \cdot d_{\text{SL}}$ (ambil 40% posisi, geser SL ke *breakeven*).
  * `TP2`: $2.5 \cdot d_{\text{SL}}$ (ambil 40% posisi).
  * `TP3`: *Trailing Stop* mengikuti garis SuperTrend(10, 3) pada `1H`/`4H` untuk sisa 20% posisi.
* **Position Size (Fixed Fractional Risk $r \in [0.5\%, 1.0\%]$ dari ekuitas $E$):**

  $$
  \text{Qty} = \frac{E \cdot r}{d_{\text{SL}} \cdot \text{ContractMultiplier}}
  $$
* **Cross-Asset Correlation Cap:** Hitung korelasi bergulir 30-hari $\rho_{30}(\text{XAU}, \text{BTC})$ menggunakan `gs-quant` / `skfolio`. Jika $\rho_{30} > 0.65$ (rezim *risk-off/liquidity* searah) dan kedua aset membuka posisi searah, turunkan risiko per posisi sebesar $30\%$ agar total eksposur portofolio tetap terkendali.

---

## 7. Programming Specifications, Schemas & Directory Structure

### 7.1 Monorepo Directory Structure (Untuk Gemini 4 Carbon)

```text
xau-btc-signal-engine/
├── pyproject.toml                  # Dependencies (uv / poetry, Python 3.11+)
├── docker-compose.yml              # Redis, TimescaleDB, API, Worker, Dashboard
├── .env.example                    # API Keys (FRED, TwelveData, CryptoQuant, Gemini, Telegram)
├── config/
│   ├── assets.yaml                 # Symbol configs, session windows, ATR multipliers
│   ├── weights.yaml                # Composite score weights (XAU vs BTC)
│   └── rss_feeds.yaml              # Kitco, CoinDesk, The Block, Cointelegraph, FXStreet URLs
├── vendor/
│   └── kronos/                     # Cloned shiyu-coder/Kronos model & inference wrapper
├── src/
│   ├── core/
│   │   ├── schemas.py              # Pydantic v2 data contracts
│   │   ├── redis_bus.py            # Redis Streams producer/consumer
│   │   └── db.py                   # TimescaleDB async engine (SQLAlchemy / asyncpg)
│   ├── ingestion/
│   │   ├── btc_stream.py           # cryptofeed WebSocket (trades/CVD, L2, funding, OI)
│   │   ├── btc_backfill.py         # ccxt historical OHLCV & derivatives loader
│   │   ├── xau_stream.py           # twelvedata WebSocket / MT5 bridge for XAU/USD
│   │   ├── macro_fred.py           # fredapi fetcher (DFII10, DTWEXBGS, WALCL, M2SL, CPI)
│   │   ├── cot_cftc.py             # cftc-cot weekly Gold & BTC futures parser
│   │   ├── onchain_btc.py          # CryptoQuant / Glassnode / ETF flows client
│   │   └── news_calendar.py        # RSS scraper + Economic Calendar blackout monitor
│   ├── quant/
│   │   ├── indicators.py           # ta-lib streaming + SuperTrend, Anchored VWAP, VP
│   │   ├── orderflow.py            # CVD calculator, Funding Z-Score, OI-Price regime
│   │   ├── sentiment_finbert.py    # ProsusAI/finbert batch/realtime scorer + time decay
│   │   ├── kronos_predictor.py     # Zero-shot K-line forecast & volatility wrapper
│   │   └── signal_scorer.py        # Composite Signal Engine + Hard Gate Evaluator
│   ├── agents/
│   │   ├── graph.py                # Gemini 4 Carbon Multi-Agent Orchestrator (TradingAgents pattern)
│   │   ├── prompts.py              # System prompts (Macro, Flow, Quant, Bull/Bear, Judge)
│   │   └── tools.py                # Read-only sandboxed tools for agent verification
│   ├── risk/
│   │   ├── position_sizer.py       # ATR SL/TP ladder & fixed-fractional sizing
│   │   └── portfolio_skfolio.py    # skfolio HRP / CVaR & rolling XAU-BTC correlation cap
│   ├── backtest/
│   │   └── nautilus_runner.py      # NautilusTrader deterministic backtest harness
│   └── api/
│       ├── main.py                 # FastAPI REST + WebSocket server (/ws/signals)
│       └── notifier_telegram.py    # Real-time signal alert dispatcher
└── tests/
    ├── test_indicators.py          # Unit tests vs TA-Lib reference values
    ├── test_signal_scorer.py       # Hard gate & blackout mode tests
    └── test_no_lookahead.py        # Anti-leakage verification on historical bars
```

### 7.2 Core Pydantic v2 Data Contracts (`src/core/schemas.py`)

```python
from datetime import datetime
from enum import Enum
from typing import Dict, List, Optional
from pydantic import BaseModel, Field

class AssetSymbol(str, Enum):
    XAUUSD = "XAU/USD"
    BTCUSDT = "BTC/USDT"

class SignalDirection(str, Enum):
    STRONG_BUY = "STRONG_BUY"
    BUY = "BUY"
    NEUTRAL = "NEUTRAL"
    SELL = "SELL"
    STRONG_SELL = "STRONG_SELL"

class FactorBreakdown(BaseModel):
    trend_score: float = Field(..., ge=-1.0, le=1.0)
    fundamental_score: float = Field(..., ge=-1.0, le=1.0)
    orderflow_score: float = Field(..., ge=-1.0, le=1.0)
    momentum_score: float = Field(..., ge=-1.0, le=1.0)
    kronos_score: float = Field(..., ge=-1.0, le=1.0)
    news_score: float = Field(..., ge=-1.0, le=1.0)

class RiskPlan(BaseModel):
    entry_price: float
    stop_loss: float
    take_profit_1: float
    take_profit_2: float
    trailing_stop_rule: str = "SuperTrend(10,3) on H1/H4"
    atr_14: float
    risk_reward_ratio: float
    suggested_risk_pct: float = Field(..., le=1.0)
    correlation_penalty_applied: bool = False

class AgentSynthesis(BaseModel):
    bull_thesis: List[str]
    bear_thesis: List[str]
    key_invalidation_level: float
    macro_regime_summary: str
    confidence_adjustment: float = Field(..., ge=-10.0, le=10.0)

class CompositeSignal(BaseModel):
    signal_id: str
    timestamp_utc: datetime
    asset: AssetSymbol
    timeframe: str
    direction: SignalDirection
    composite_score: float = Field(..., ge=-100.0, le=100.0)
    blackout_active: bool
    blackout_reason: Optional[str] = None
    factors: FactorBreakdown
    risk_plan: Optional[RiskPlan] = None
    agent_synthesis: Optional[AgentSynthesis] = None
    source_timestamps: Dict[str, datetime]
```

### 7.3 Redis Streams & FastAPI Endpoints

* **Redis Streams:**
  * `stream:ohlcv:{asset}:{tf}` — Bar tertutup (*closed candle*) yang memicu pembaruan indikator.
  * `stream:orderflow:{asset}` — Agregasi CVD, L2 imbalance, dan liquidation per 1 menit.
  * `stream:news:scored` — Headline baru yang telah diberi skor oleh FinBERT.
  * `stream:signals:live` — Objek `CompositeSignal` final untuk diteruskan ke WebSocket & Telegram.
* **FastAPI Endpoints:**
  * `GET /api/v1/signals/latest?asset=XAU/USD` — Mengambil sinyal terakhir beserta *factor breakdown* dan *agent synthesis*.
  * `GET /api/v1/context/macro-onchain` — Snapshot *real yield*, DXY, CFTC COT, Net Liquidity, BTC ETF Flows, dan MVRV.
  * `GET /api/v1/calendar/blackouts` — Daftar jendela *blackout* event makro 48 jam ke depan.
  * `WS /ws/signals` — Streaming JSON `CompositeSignal` secara *real-time* ke frontend atau klien eksternal.

### 7.4 Multi-Agent Synthesis Protocol (Khusus Gemini 4 Carbon)

Agar sintesis LLM cepat, terukur, dan tidak berhalusinasi:

* Agen **tidak pernah menghitung indikator secara manual**; agen hanya menerima JSON terverifikasi dari `quant/signal_scorer.py`, `ingestion/macro_fred.py`, `ingestion/onchain_btc.py`, dan 10 headline berita teratas dari `quant/sentiment_finbert.py`.
* Agen hanya dipicu ketika $|S_{\text{total}}| \ge 35$ (kandidat sinyal aktif) atau saat terjadi perubahan rezim (*SuperTrend flip* / lonjakan volatilitas $> 2\sigma$) untuk menghemat biaya token dan latensi.
* Output wajib mematuhi skema `AgentSynthesis` (structured output) dengan batas penyesuaian skor maksimal $\pm 10$ poin (agen dapat menurunkan keyakinan sinyal jika menemukan kontradiksi kualitatif, tetapi tidak boleh mem-bypass `BLACKOUT_MODE` atau `HTF Hard Gate`).

---

## 8. Phased Implementation Roadmap (Action Plan for Gemini 4 Carbon)

Instruksi eksekusi bertahap untuk **Gemini 4 Carbon**:

### Sprint 0 — Repository Bootstrap & Infrastructure (Hari 1–2)

1. Inisialisasi monorepo dengan `pyproject.toml`, `docker-compose.yml` (Redis 7 + TimescaleDB), dan skema Pydantic `src/core/schemas.py`.
2. Setup migrasi tabel TimescaleDB (`ohlcv_bars`, `macro_series`, `onchain_metrics`, `news_events`, `signals_log`).
3. **Acceptance Criteria:** `docker compose up -d` berjalan bersih; unit test konektivitas Redis & TimescaleDB lulus 100%.

### Sprint 1 — Real-Time Data Feeds & Macro/On-Chain Ingestion (Hari 3–5)

1. Implementasikan `btc_stream.py` menggunakan [cryptofeed](https://github.com/bmoscon/cryptofeed) (`TRADES`, `FUNDING`, `OPEN_INTEREST`, `CANDLES`) dan `btc_backfill.py` menggunakan [ccxt](https://github.com/orgs/ccxt/repositories).
2. Implementasikan `xau_stream.py` menggunakan [twelvedata-python](https://github.com/twelvedata/twelvedata-python) WebSocket (`XAU/USD`).
3. Implementasikan `macro_fred.py` ([fredapi](https://github.com/mortada/fredapi)), `cot_cftc.py` ([cftc-cot](https://github.com/Mcamin/cftc-cot)), dan `onchain_btc.py` (CryptoQuant API + fallback scraper publik).
4. **Acceptance Criteria:** Data *live* `BTC/USDT` dan `XAU/USD` mengalir ke Redis Streams dan tersimpan di TimescaleDB tanpa *duplicate timestamps* atau *missing candles*.

### Sprint 2 — Quant Engine, Order Flow & News Sentiment (Hari 6–9)

1. Implementasikan `indicators.py` menggunakan [ta-lib-python](https://github.com/ta-lib/ta-lib-python) (`talib.stream`) + implementasi Polars/NumPy untuk SuperTrend(10, 3), Anchored VWAP, dan Volume Profile.
2. Implementasikan `orderflow.py` (CVD dari *taker trades*, Funding Rate Z-Score, OI Delta).
3. Implementasikan `news_calendar.py` (RSS Kitco, CoinDesk, The Block, Cointelegraph, FXStreet + kalender blackout FOMC/CPI/NFP) dan `sentiment_finbert.py` ([ProsusAI/finBERT](https://github.com/ProsusAI/finBERT) dengan *time decay*).
4. **Acceptance Criteria:** Semua rumus di Bagian 6 tervalidasi lewat `pytest` dengan toleransi kesalahan $< 10^{-6}$ terhadap nilai referensi TA-Lib dan nol *look-ahead bias*.

### Sprint 3 — Kronos Foundation Model, Composite Scorer & Risk Engine (Hari 10–13)

1. Clone [shiyu-coder/Kronos](https://github.com/shiyu-coder/Kronos) ke `vendor/kronos/` dan bungkus inferensi *zero-shot* di `kronos_predictor.py` (berjalan asinkron di worker terpisah agar tidak memblokir *hot path*).
2. Implementasikan `signal_scorer.py` (bobot XAU & BTC + Hard Gates) dan `risk/position_sizer.py` + `risk/portfolio_skfolio.py` ([skfolio](https://github.com/skfolio/skfolio)).
3. **Acceptance Criteria:** Sistem menghasilkan objek `CompositeSignal` lengkap dengan `RiskPlan` setiap bar `1H`/`4H` ditutup dan memblokir sinyal saat simulasi `BLACKOUT_MODE = True`.

### Sprint 4 — Multi-Agent Synthesis (Gemini 4 Carbon), API & Alerts (Hari 14–16)

1. Implementasikan `src/agents/graph.py` mengikuti pola multi-agen [TradingAgents](https://github.com/tauricresearch/tradingagents) (Bull/Bear Debate + Macro/Flow verification) menggunakan Gemini API dengan *structured JSON output*.
2. Bangun `src/api/main.py` (FastAPI REST + WebSocket) dan `notifier_telegram.py`.
3. **Acceptance Criteria:** Sinyal real-time terkirim ke WebSocket & Telegram dalam $< 5$ detik setelah *candle close* (termasuk rasionalisasi Bull/Bear dan level SL/TP).

### Sprint 5 — Deterministic Backtesting & Paper Validation (Hari 17–21)

1. Integrasikan logika sinyal ke [NautilusTrader](https://github.com/nautechsystems/nautilus_trader) (`src/backtest/nautilus_runner.py`) menggunakan data historis minimal 2 tahun untuk XAU/USD dan BTC/USDT (dengan *point-in-time* ALFRED agar bebas bias revisi makro).
2. Evaluasi metrik wajib: **Sharpe Ratio, Sortino Ratio, Max Drawdown, Win Rate, Profit Factor, dan RankIC** (mengacu pada metodologi [Qlib](https://github.com/microsoft/qlib) dan [ML for Trading](https://github.com/stefan-jansen/machine-learning-for-trading)).
3. Jalankan *paper forward-test* selama minimal 14 hari sebelum mempertimbangkan integrasi eksekusi otomatis.
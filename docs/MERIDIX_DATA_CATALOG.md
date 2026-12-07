# MERIDIX Institutional Terminal — Data Catalog & Provider Capability Matrix

> **Security Rule:** Credentials are referenced strictly by environment variable **NAME** only. Secret values are never printed, logged, or committed.

---

## 1. Environment Credential Inventory (Variable Names Only)

| Variable Name | Purpose | Required for Paper/Research Mode? | Fallback / Degraded Behavior |
| :--- | :--- | :--- | :--- |
| `APP_ENV` / `EXECUTION_MODE` | Environment & execution isolation (`paper` default) | Yes (defaults to `paper`) | Hard-locks live execution off unless explicitly authorized |
| `SQLITE_FALLBACK_PATH` / `DATABASE_URL` | Local SQLite WAL / TimescaleDB storage | No (auto-creates local SQLite) | `data/rt_market.sqlite3` & `data/meridix_terminal.sqlite3` |
| `REDIS_URL` | Event bus & sliding-window rate limiter | No | In-memory bounded async queue + local sliding window |
| `TWELVEDATA_API_KEY` | Spot `XAU/USD` intraday bars | Optional | Hyperliquid `PAXG-PERP` + local `xau_usd_1h.csv.gz` |
| `FRED_API_KEY` | Macro liquidity (`DFII10`, `WALCL`, `DXY`) | Optional | Local `fred_macro_2020_2026.csv.gz` archive |
| `BYKARANTELI_API_KEY` / `BYKARANTELI_EXTRA_KEYS` | 53-Exchange Collector (13-venue liquidations, LiqMap, 5-venue options, `$1M+` CEX sweeps, Hyperliquid whale wallets, funding arb, FOMC/CPI reactions, Fear & Greed) | Configured (round-robin multi-key pool) | Cached TTL (`75s–300s`) + Hyperliquid direct L2/OI fallback |
| `COINGECKO_API_KEY` | Global market cap, `BTC.D`, live circulating/max supply, & verified multi-exchange quotes (`±2%` depth) | Configured (`100 req/min`) | Cached `75s–90s` TTL |
| `COINMARKETCAP_API_KEY` | Global dominance (`BTC.D`, `ETH.D`, DeFi/Stablecoin MCAP) & supply cross-verification | Configured (`50 req/min`) | Cached `150s` TTL + CoinGecko fallback |
| `CRYPTOQUANT_API_KEY` | Endpoint catalog authentication & on-chain capability check | Configured | Verified catalog status (`245` endpoints); live whale/liquidation streams served via ByKaranteli |
| `GLASSNODE_API_KEY` / `COINGLASS_API_KEY` | Optional commercial entity labels | Optional | Replaced in production by `BYKARANTELI_API_KEY` 53-venue collector |
| `GEMINI_API_KEY` | Optional LLM narrative synthesis | Optional | Deterministic quantitative & rule-based evidence synthesis |
| `SUPABASE_URL` / `SUPABASE_PUBLISHABLE_KEY` / `SUPABASE_SECRET_KEY` | Auth & control-plane RLS | Optional in local dev | Local JWT / read-only terminal research mode |

---

## 2. Canonical Instrument Registry (Initial Supported Universe)

Every instrument maintains explicit chain/contract identity, venue symbol mappings, quote/settlement currency, contract type (`PERPETUAL`, `SPOT`, `OPTION`), linear/inverse flag, tick size, and lot size:

| Canonical ID | Symbol | Name | Sector | Hyperliquid | OKX Swap / Spot | Kraken / Coinbase | Deribit Options | Quote / Settle |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `CRYPTO:BTC-PERP` | `BTC` | Bitcoin | Layer 1 | `BTC` | `BTC-USDT-SWAP` / `BTC-USDT` | `XXBTZUSD` / `BTC-USD` | `BTC` | `USD` / `USDC` |
| `CRYPTO:ETH-PERP` | `ETH` | Ethereum | Layer 1 | `ETH` | `ETH-USDT-SWAP` / `ETH-USDT` | `XETHZUSD` / `ETH-USD` | `ETH` | `USD` / `USDC` |
| `CRYPTO:SOL-PERP` | `SOL` | Solana | Layer 1 | `SOL` | `SOL-USDT-SWAP` / `SOL-USDT` | `SOLUSD` / `SOL-USD` | `SOL` | `USD` / `USDC` |
| `CRYPTO:HYPE-PERP` | `HYPE` | Hyperliquid | Perp DEX | `HYPE` | `HYPE-USDT-SWAP` | — | — | `USD` / `USDC` |
| `CRYPTO:BNB-PERP` | `BNB` | BNB | Layer 1 | `BNB` | `BNB-USDT-SWAP` / `BNB-USDT` | — | — | `USD` / `USDC` |
| `CRYPTO:LINK-PERP` | `LINK` | Chainlink | AI & Infra | `LINK` | `LINK-USDT-SWAP` / `LINK-USDT` | `LINKUSD` / `LINK-USD` | — | `USD` / `USDC` |
| `CRYPTO:XRP-PERP` | `XRP` | XRP | Layer 1 | `XRP` | `XRP-USDT-SWAP` / `XRP-USDT` | `XXRPZUSD` / `XRP-USD` | — | `USD` / `USDC` |
| `CRYPTO:DOGE-PERP` | `DOGE` | Dogecoin | Memecoins | `DOGE` | `DOGE-USDT-SWAP` / `DOGE-USDT` | `XDGUSD` / `DOGE-USD` | — | `USD` / `USDC` |
| `CRYPTO:AVAX-PERP` | `AVAX` | Avalanche | Layer 1 | `AVAX` | `AVAX-USDT-SWAP` / `AVAX-USDT` | `AVAXUSD` / `AVAX-USD` | — | `USD` / `USDC` |
| `CRYPTO:SUI-PERP` | `SUI` | Sui | Layer 1 | `SUI` | `SUI-USDT-SWAP` / `SUI-USDT` | — / `SUI-USD` | — | `USD` / `USDC` |
| `CMDTY:PAXG-PERP` | `PAXG` | PAX Gold (`XAU`) | RWA / Gold | `PAXG` | `PAXG-USDT` | `PAXGUSD` / `PAXG-USD` | — | `USD` / `USDC` |

> **Quote Separation Rule:** `USD`, `USDT`, and `USDC` quotes are tracked explicitly per venue and never silently merged without displaying venue quote currency and basis bps.

---

## 3. Authorized Data Sources, Capabilities & Observed vs Estimated Semantics

| Provider | Endpoint Class | Auth | Rate Budget | Modules Powered | Data Classification |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Hyperliquid Public API** (`api.hyperliquid.xyz/info`) | `metaAndAssetCtxs`, `l2Book`, `recentTrades`, `candleSnapshot`, `fundingHistory` | Public | `< 600 weight/min` (governed) | `MKT`, `CHART`, `LIQ` (01/02), `FLOW` (03), `WHALE` (04), `DERIV` (05), `XVEN` (11) | `OBSERVED` (L2 book, trades, OI, funding, candles); `MODELED_ESTIMATE` (liquidation leverage bands) |
| **OKX Public API** (`www.okx.com/api/v5`) | `market/tickers`, `public/liquidation-orders`, `public/open-interest`, `public/funding-rate` | Public | `< 10 req/2s` | `LIQ` (02 observed liquidations), `DERIV` (05), `XVEN` (11) | `OBSERVED` |
| **Deribit Public API** (`www.deribit.com/api/v2/public`) | `get_book_summary_by_currency` (`kind=option`) | Public | `< 5 req/s` | `OPT` (06 Options Chain, Smile, Skew, OI by Strike) | `OBSERVED` quotes/OI; `MODELED_ESTIMATE` Black-76 Greeks & Dealer Gamma |
| **Kraken & Coinbase Public APIs** | `/0/public/Ticker`, `/products/{id}/ticker` | Public | `< 2 req/s` | `XVEN` (11 Cross-Exchange Spot Reference & Basis) | `OBSERVED` |
| **DeFiLlama Public API** (`api.llama.fi`, `stablecoins.llama.fi`) | `/v2/chains`, `/protocols`, `/stablecoins` | Public | Cached 5m TTL | `CAP` (08 Sector/Chain TVL & Stablecoins), `FUND` (12 Protocol TVL) | `OBSERVED` TVL & Stablecoin supply (explicitly separated from price return) |
| **Public Crypto/Macro RSS Feeds** | Configured in `config/rss_feeds.yaml` | Public | Cached 3m TTL | `RADAR` (07 Sanitized News Clusters), `CAL` (12) | `OBSERVED` publication timestamp + untrusted text sanitized |
| **ByKaranteli 53-Venue Collector API** (`bykaranteli.com/api/*`) | `public/liquidations`, `liqmap/public`, `public/options/chain`, `public/options/surface`, `public/whales`, `public/hyperliquid-whales`, `public/funding-arb`, `public/events`, `public/indices` | `BYKARANTELI_API_KEY` (+ `BYKARANTELI_EXTRA_KEYS` round-robin) | `30 req/min/key` (75–300s TTL cache uses `< 5 req/min`) | `MKT`, `LIQ` (02), `WHALE` (04), `DERIV` (05), `OPT` (06), `FUND/CAL` (12) | `OBSERVED` (13-exchange recorded liquidations, 5-venue options OI/walls, `$1M+` sweeps, Hyperliquid whale wallets, FOMC/CPI reactions) |
| **CoinGecko Demo API** (`api.coingecko.com/api/v3`) | `/global`, `/coins/markets`, `/coins/{id}/tickers?depth=true` | `COINGECKO_API_KEY` | `100 req/min` (75–90s TTL cache) | `MKT`, `DERIV` (spot ref), `XVEN` (11 multi-exchange quotes & `±2%` depth), `FUND` (12 live supply/FDV/ATH) | `OBSERVED` |
| **CoinMarketCap API** (`pro-api.coinmarketcap.com/v1`) | `global-metrics/quotes/latest`, `cryptocurrency/quotes/latest` | `COINMARKETCAP_API_KEY` | `50 req/min` (150s TTL cache) | `MKT` (true global MCAP & `BTC.D`), `FUND` (12 supply cross-check) | `OBSERVED` |
| **CryptoQuant API** (`api.cryptoquant.com/v1`) | `discovery/endpoints` | `CRYPTOQUANT_API_KEY` | Cached 10m TTL | `BOOT` capability & plan-tier telemetry | `OBSERVED` metadata |
| **Local Verified Parquet/CSV Archives** | `data/parquet/*.csv.gz` | Local | Instant | `CHART`, `MEM` (09 PIT Similarity), `REGIME` (10), `LAB` (13), `ORACLE` (14) | `OBSERVED` historical OHLCV (`available_at = bar_close_utc`) |

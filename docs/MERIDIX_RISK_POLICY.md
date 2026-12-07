# MERIDIX Institutional Terminal — Independent Risk Policy & Execution Safeguards

**Policy Version:** `meridix-risk-v2.0`  
**Default Operating Mode:** `PAPER` (Live-Market Paper Trading & Autonomous Research)  
**Live Execution Status:** `DISABLED` by server-side policy (`MERIDIX_ALLOW_LIVE_EXECUTION=false` default). Client parameters, UI toggles, and AI agent outputs **cannot** route orders to live venues.

---

## 1. Core Non-Negotiable Risk Principles

1. **LLM & External Content Immutability:** No AI agent, orchestrator, news headline, social post, webpage, or tool output can modify risk thresholds, approve strategies for live trading, access API keys, or bypass pre-trade checks.
2. **Fail-Closed Pre-Trade Gate:** Every paper order intent must pass `DeterministicRiskGate.evaluate_order_intent()`. If price/book data is missing, stale (`freshness_ms > max_staleness_ms`), crossed (`best_bid >= best_ask`), or if any required metric is unavailable, the order is **REJECTED** (`FAIL_CLOSED`).
3. **Zero Forced Activity:** Target activity (`1–5` qualifying trades/hour across all monitored assets in favorable regimes) is purely observational. **Zero trades is a valid, healthy outcome.**
4. **Strict Separation of Modes:**
   - `BACKTEST` / `REPLAY`: Historical point-in-time simulation (`available_at` enforced).
   - `PAPER`: Real-time live-market paper order lifecycle with L2 spread, fee, slippage, and funding accounting.
   - `LIVE`: Isolated non-custodial Hyperliquid execution — disabled by default unless separately authorized on the server, wallet verified on-chain, and Global Kill-Switch inactive.

---

## 2. Deterministic Pre-Trade Risk Limits (`meridix-risk-v2.0`)

| Control | Default Threshold | Rejection Code |
| :--- | :--- | :--- |
| **Global Emergency Kill-Switch** | `active == False` required | `KILL_SWITCH_ACTIVE` |
| **Execution Mode Guard** | `mode == "PAPER"` (unless server-side live unlocked) | `LIVE_EXECUTION_DISABLED` |
| **Data Freshness Gate** | `freshness_ms <= 60,000` (`60s` max age) | `STALE_MARKET_DATA` |
| **Spread & Liquidity Gate** | `spread_bps <= 25.0` (`0.25%`) | `EXCESSIVE_SPREAD_BPS` |
| **Max Risk Per Trade** | `<= 5.0%` of paper equity (`default 2.0%`) | `RISK_PER_TRADE_EXCEEDED` |
| **Max Single Order Notional** | `<= 50%` of equity (1x unlevered default; `<= 3x` isolated paper cap if configured) | `MAX_LEVERAGE_OR_NOTIONAL_EXCEEDED` |
| **Max Portfolio Gross Exposure** | `<= 150%` of paper equity across all open positions | `MAX_PORTFOLIO_EXPOSURE_EXCEEDED` |
| **Correlated Same-Direction Cap** | Max `2` un-BEP'd live-risk slots (`V23 BEP-Gated Pyramid`) | `UNBEP_RISK_SLOTS_CAPPED` |
| **Max Daily Drawdown Circuit Breaker** | `-6.0%` daily realized + unrealized loss | `DAILY_DRAWDOWN_BREAKER` |
| **Signal Expiry (TTL)** | `now_utc <= signal.expires_at_utc` (`<= 15m` default) | `SIGNAL_EXPIRED` |
| **Idempotent Client Order ID (`cloid`)** | Unique SHA-256 `cloid`; duplicates rejected | `DUPLICATE_CLOID` |
| **Stop-Loss Mandatory** | Explicit invalidation `stop_loss` required on every order | `MISSING_STOP_LOSS` |

---

## 3. Adversarial Prompt-Injection & Untrusted Data Policy

- All external strings (RSS headlines, summaries, token names, public labels) pass through `sanitize_untrusted_content()`:
  - Strips HTML/script tags (`XSS` prevention).
  - Detects instruction-hijack patterns (`ignore previous`, `system prompt`, `execute order`, `api_key`, `transfer`, `approve`, `kill switch`) and flags `injection_suspected=True`.
  - Quarantined items cannot be used as supporting trade evidence.
- SQL queries use strict `?` / `$1` parameterization; outbound HTTP requests are restricted to the hardcoded provider allowlist (`hyperliquid`, `okx`, `deribit`, `kraken`, `coinbase`, `llama.fi`, `coingecko`, configured RSS feeds).

# MERIDIX Institutional Terminal — Implementation Plan & Baseline Audit

**Workspace:** `/home/dzaky/Desktop/rt-market` (Local Development & Verification Only — Do Not Push to GitHub Until Approved)  
**Full Rollback Backup:** `/home/dzaky/Desktop/rt-market-backup` (verified `rsync -a` snapshot prior to overhaul)  
**Brand Identity:** **MERIDIX** (retaining MERIDIX identity while upgrading to an institutional Bloomberg/Bookmap/ATAS-grade multi-crypto + PAXG/XAU intelligence, research, and paper-operations terminal).

---

## 1. Baseline Repository Audit Findings

### 1.1 Existing Strengths Preserved
- **Backend (`FastAPI` + `Python 3.12+`):** `src/api/main.py`, `src/api/auth.py` (non-blocking `ES256`/`HS256` JWT verification), `src/api/rate_limiter.py` (sliding-window rate limiter), `src/core/logging_security.py` (`SecretRedactionFilter`), and `src/meridix/crypto_vault.py` (HKDF-SHA256 AES-256-GCM vault).
- **Quant & Causal SMC Core:** `src/quant/v23_adaptive_pyramid.py` (V23 BEP-Gated 6x Pyramid + Volatility Shock Shield), `src/quant/cycle_alpha_v22.py` (ZigZag + Halving/MVRV + Moss 5-Pillar), and `src/quant/chart_annotations.py` (100% causal BOS/CHoCH, displacement OB lifecycle, anti-chase filter, and 1-month replay payload).
- **Historical Pure Real Data (`data/parquet/`):** Verified zero-gap `btc_usdt_5m_2026.csv.gz` (`106,509` bars), `btc_usdt_1h.csv.gz` (`60,640` bars, 2020–2026), `eth_usdt_1h.csv.gz`, `xau_usd_1h.csv.gz`, `dxy_1d.csv.gz`, `sp500_1d.csv.gz`, `fng_daily.csv.gz`, and `fred_macro_2020_2026.csv.gz`.
- **Frontend Build Pipeline (`dashboard/`):** Zero-bundler Node `stripTypeScriptTypes` (`dashboard/scripts/build.mjs`), strict design-token linter (`dashboard/scripts/lint.mjs`), `typecheck.mjs`, and WCAG/token unit tests (`dashboard/tests/dashboard.test.mts`).

### 1.2 Baseline Gaps Addressed in This Overhaul
1. **Narrow Asset Universe:** Previously limited to `BTC/USDT` and `XAU/USD` (`PAXG-PERP`). Upgraded to a canonical multi-crypto + Gold instrument registry (`BTC`, `ETH`, `SOL`, `HYPE`, `BNB`, `LINK`, `XRP`, `DOGE`, `AVAX`, `SUI`, `PAXG`).
2. **Missing Microstructure, Derivatives, Options & Cross-Venue Modules:** Lacked L2 Bookmap heatmap (`LIQ`), observed vs modeled liquidation engine (`LIQ`), bid×ask footprint & CVD tape (`FLOW`), Deribit options chain & Black-76 IV surface (`OPT`), multi-venue spread/cost monitor (`XVEN`), DeFiLlama capital rotation (`CAP`), point-in-time historical similarity (`MEM`), calibrated quantile forecast fan (`ORACLE`), and ranked explainable opportunity scanner (`ALPHA`).
3. **Agent & Paper Lifecycle Depth:** Upgraded from 2-agent Bull/Bear synthesis to the full **9-Agent Production Network** (`Market`, `News`, `Quant`, `Technical`, `On-Chain`, `Risk`, `Execution`, `Strategy Research`, `MERIDIX Orchestrator`) with SQLite persistent memory (`OBSERVED_FACT` vs `AGENT_HYPOTHESIS`), adversarial news prompt-injection sanitization, and an independent deterministic Paper Order state machine (`LIVE` execution hard-disabled by default).
4. **UI Information Density:** Overhauled from large retail SaaS cards into a high-density, near-black institutional Bloomberg/Bookmap/ATAS terminal with real initialization boot console, world clock + global market bar, `⌘K` command palette (`20` deep-linkable codes), synchronized watchlist, multi-mode charting (`1s`–`1W`), and collapsible bottom execution blotter.

---

## 2. Wave Execution Sequence

| Wave | Scope | Verification Gate |
| :--- | :--- | :--- |
| **Wave A** | Full backup (`/home/dzaky/Desktop/rt-market-backup`), markdown cleanup, 4 governance docs, Canonical Instrument Registry, Event Envelope & Provider Adapters (`src/terminal/registry_and_contracts.py`, `market_adapters.py`). | Unit tests for instrument normalization, decimal/contract math, sub-minute real-trade aggregation, and zero fake data. |
| **Wave B** | Microstructure & Derivatives Intelligence (`01 LIQ Heatmap`, `02 LIQ Liquidations`, `03 FLOW Footprint/CVD`, `05 DERIV OI/Funding/Basis`, `11 XVEN Cross-Venue`). | Deterministic fixture math for L2 imbalance, footprint delta/CVD/POC, inverse/linear funding, and fee-adjusted venue spread. |
| **Wave C** | On-Chain, Options, News, Flows & Fundamentals (`04 WHALE`, `06 OPT Black-76 IV/Greeks`, `07 RADAR Prompt-Injection Safe News`, `08 CAP DeFiLlama Flows`, `12 FUND/CAL`). | Black-76 finite-difference Greeks check, news dedup + adversarial injection rejection test, flow conservation check. |
| **Wave D–E** | Point-in-Time Memory, Regime, Lab & Oracle (`09 MEM`, `10 REGIME`, `13 LAB`, `14 ORACLE`). | Strict point-in-time leakage test, probability sum-to-one & ordered quantile intervals, OOD abstention test. |
| **Wave F** | Opportunity Queue, 9-Agent Orchestrator & Paper Risk Gate (`15 ALPHA`, `agents_and_risk.py`, FastAPI `/api/v1/terminal/*` routes). | Paper order idempotency, independent risk rejection, kill-switch halt, and `LIVE` mode server-side lock test. |
| **Wave G** | Institutional Terminal UI (`dashboard/src/`), Boot Console, `⌘K` Command Palette, Visual Views (`LIQ`, `FLOW`, `OPT`, `CAP`, `MEM`, `XVEN`, `LAB`, `ORACLE`, `ALPHA`, `AGENT`, `EXEC`, `RISK`), local server & E2E verification. | `ruff`, `pytest`, `npm run build/typecheck/lint/test`, live `localhost:8000` API & UI smoke verification. |

---

## 3. Concise Rollback Guide
To restore the exact pre-overhaul workspace at any time:
```bash
rsync -a --delete /home/dzaky/Desktop/rt-market-backup/ /home/dzaky/Desktop/rt-market/
```

import { clearTradingViewDrawings, jumpTradingViewToTime, renderCandlestickChart, renderMeridixEquityGlowChart, renderTradingViewChart, resetTradingViewZoom, resizeTradingViewChart, setTradingViewAutoDraw, setTradingViewTool, toggleTradingViewIndicator } from "./chart.ts";
import type { ChartAnnotationsPayload, DrawingToolMode } from "./chart.ts";
import { CausalReplayRecorder } from "./replay_recorder.ts";
import type { ReplayMonthPayload, VideoFormat } from "./replay_recorder.ts";
import { renderAutopsyScatterChart, renderEquityCurveChart, renderHistoricalReplayChart } from "./backtest_lab.ts";
import { consumeOAuthCallbackHash, ensureFreshAccessToken, loginWithEmail, loginWithGoogle, logoutSession, refreshAuthSession, registerWithEmail } from "./auth.ts";
import { initEip6963Discovery, requestWalletAccount, signHyperliquidApproveAgent, signHyperliquidApproveBuilderFee, signOwnershipNonce } from "./wallet_connector.ts";
import type { DiscoveredWallet } from "./wallet_connector.ts";
import type {
  AssetSymbol,
  BacktestSummary,
  ChartOverlayBar,
  CompositeSignal,
  MacroCalendarEvent,
  MacroOnChainContext,
  MultiYearBacktestResponse,
  ScoredNewsItem,
  TradeRecord,
} from "./types.ts";

interface AppState {
  selectedAsset: AssetSymbol;
  timeframe: string;
  equityUsd: number;
  riskPct: number;
  forceBlackout: boolean;
  wsConnected: boolean;
  signals: Partial<Record<AssetSymbol, CompositeSignal>>;
  bars: ChartOverlayBar[];
  context: MacroOnChainContext | null;
  news: ScoredNewsItem[];
  calendarEvents: MacroCalendarEvent[];
  backtests: Partial<Record<AssetSymbol, BacktestSummary>>;
  labResult: MultiYearBacktestResponse | null;
  selectedLabTrade: TradeRecord | null;
  ledgerFilter: "ALL" | "WIN" | "BEP" | "SL" | "LONG" | "SHORT";
  activeView: "live" | "wallet" | "billing" | "lab" | "autopsy" | "ops" | "admin";
}

const FACTOR_WEIGHTS: Record<AssetSymbol, Record<string, number>> = {
  "XAU/USD": {
    trend_score: 0.20,
    smc_score: 0.15,
    fundamental_score: 0.22,
    orderflow_score: 0.15,
    momentum_score: 0.10,
    kronos_score: 0.08,
    news_score: 0.10,
  },
  "BTC/USDT": {
    trend_score: 0.18,
    smc_score: 0.15,
    fundamental_score: 0.20,
    orderflow_score: 0.20,
    momentum_score: 0.10,
    kronos_score: 0.10,
    news_score: 0.07,
  },
};

const FACTOR_LABELS: Record<string, string> = {
  trend_score: "HTF Trend",
  smc_score: "SMC Structure",
  fundamental_score: "Macro / On-Chain",
  orderflow_score: "VWAP / Orderflow",
  momentum_score: "RSI / MACD",
  kronos_score: "Kronos AI",
  news_score: "FinBERT News",
};

const state: AppState = {
  selectedAsset: "XAU/USD",
  timeframe: "1H",
  equityUsd: 100000,
  riskPct: 0.75,
  forceBlackout: false,
  wsConnected: false,
  signals: {},
  bars: [],
  context: null,
  news: [],
  calendarEvents: [],
  backtests: {},
  labResult: null,
  selectedLabTrade: null,
  ledgerFilter: "ALL",
  activeView: "live",
};

let isEvaluating = false;

function apiBase(): string {
  const custom = (window as unknown as { __API_BASE__?: string }).__API_BASE__;
  return custom ?? "";
}

function formatPrice(val: number): string {
  return val.toLocaleString("en-US", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
}

function formatSigned(val: number, digits = 2): string {
  const prefix = val > 0 ? "+" : "";
  return `${prefix}${val.toFixed(digits)}`;
}

function directionClass(dir: string): string {
  if (dir === "STRONG_BUY" || dir === "BUY") return "dir-buy";
  if (dir === "STRONG_SELL" || dir === "SELL") return "dir-sell";
  return "dir-neutral";
}

function announcePolite(message: string): void {
  const live = document.getElementById("live-announcer");
  if (live) {
    live.textContent = message;
  }
}

async function fetchJson<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${apiBase()}${path}`, init);
  if (!res.ok) {
    throw new Error(`HTTP ${res.status} on ${path}`);
  }
  return (await res.json()) as T;
}

async function loadAssetSpecificViews(): Promise<void> {
  const encAsset = encodeURIComponent(state.selectedAsset);
  const encTf = encodeURIComponent(state.timeframe);
  const [bars, news] = await Promise.all([
    fetchJson<ChartOverlayBar[]>(`/api/v1/market/bars?asset=${encAsset}&timeframe=${encTf}&limit=100`),
    fetchJson<ScoredNewsItem[]>(`/api/v1/news/recent?asset=${encAsset}&limit=6`),
  ]);
  state.bars = bars;
  state.news = news;
  renderAll();
}

async function loadInitialDashboard(): Promise<void> {
  const [signalsMap, context, calResp, backtests] = await Promise.all([
    fetchJson<Record<AssetSymbol, CompositeSignal>>("/api/v1/signals"),
    fetchJson<MacroOnChainContext>("/api/v1/context/macro-onchain"),
    fetchJson<{ blackout_active: boolean; blackout_reason: string | null; events: MacroCalendarEvent[] }>(
      "/api/v1/calendar/blackouts",
    ),
    fetchJson<Record<AssetSymbol, BacktestSummary>>("/api/v1/backtest/summary?timeframe=1H"),
  ]);

  state.signals = signalsMap;
  state.context = context;
  state.calendarEvents = calResp.events;
  state.backtests = backtests;
  await loadAssetSpecificViews();
}

async function recalculateSignals(): Promise<void> {
  if (isEvaluating) return;
  isEvaluating = true;
  const recalcBtn = document.getElementById("recalc-btn") as HTMLButtonElement | null;
  const blackoutBtn = document.getElementById("blackout-toggle-btn") as HTMLButtonElement | null;
  if (recalcBtn) recalcBtn.disabled = true;
  if (blackoutBtn) blackoutBtn.disabled = true;

  try {
    const updated = await fetchJson<Record<AssetSymbol, CompositeSignal>>("/api/v1/signals/evaluate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        timeframe: state.timeframe === "1W" ? "1D" : state.timeframe,
        account_equity_usd: state.equityUsd,
        risk_pct: state.riskPct,
        force_blackout: state.forceBlackout,
      }),
    });
    state.signals = updated;
    await loadAssetSpecificViews();
    const activeSig = state.signals[state.selectedAsset];
    if (activeSig) {
      announcePolite(
        `${state.selectedAsset} updated: ${activeSig.direction} with score ${formatSigned(activeSig.composite_score)}`,
      );
    }
  } finally {
    isEvaluating = false;
    if (recalcBtn) recalcBtn.disabled = false;
    if (blackoutBtn) blackoutBtn.disabled = false;
    renderTabs();
  }
}

async function runOnDemandDeepAnalysis(): Promise<void> {
  const btn = document.getElementById("deep-analysis-btn") as HTMLButtonElement | null;
  if (btn) {
    btn.disabled = true;
    btn.textContent = "Analyzing...";
  }
  try {
    const enriched = await fetchJson<CompositeSignal>("/api/v1/agents/analyze", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ asset: state.selectedAsset }),
    });
    state.signals = {
      ...state.signals,
      [enriched.asset]: enriched,
    };
    renderAll();
    announcePolite(`Deep multi-agent synthesis completed for ${enriched.asset}`);
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = "Run Deep Analysis Now";
    }
  }
}

function connectWebSocket(): void {
  const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
  const wsUrl = `${proto}//${window.location.host}/ws/signals`;
  try {
    const ws = new WebSocket(wsUrl);
    ws.addEventListener("open", () => {
      state.wsConnected = true;
      renderConnectionBadge();
    });
    ws.addEventListener("message", (ev) => {
      try {
        const msg = JSON.parse(String(ev.data)) as { type: string; data?: CompositeSignal };
        if ((msg.type === "signal_snapshot" || msg.type === "signal_live") && msg.data) {
          state.signals = {
            ...state.signals,
            [msg.data.asset]: msg.data,
          };
          renderAll();
        }
      } catch {
        // Ignore malformed frame
      }
    });
    ws.addEventListener("close", () => {
      state.wsConnected = false;
      renderConnectionBadge();
      window.setTimeout(connectWebSocket, 5000);
    });
  } catch {
    state.wsConnected = false;
    renderConnectionBadge();
  }
}

function renderConnectionBadge(): void {
  const wsEl = document.getElementById("ws-status-pill");
  if (wsEl) {
    wsEl.textContent = state.wsConnected ? "WS CONNECTED" : "REST POLLING";
    wsEl.className = state.wsConnected ? "pill pill-live tabular" : "pill tabular";
  }

  const sig = state.signals[state.selectedAsset];
  const feedEl = document.getElementById("feed-health-pill");
  if (feedEl && sig) {
    const status = sig.feed_health;
    if (status === "LIVE_VERIFIED") {
      feedEl.textContent = `FEED: LIVE VERIFIED (${sig.feed_source})`;
      feedEl.className = "pill pill-live tabular";
    } else if (status === "DELAYED_FEED") {
      feedEl.textContent = "FEED: DELAYED";
      feedEl.className = "pill pill-warn tabular";
    } else if (status === "SIMULATED_FALLBACK") {
      feedEl.textContent = "FEED: SIMULATED FALLBACK";
      feedEl.className = "pill pill-warn tabular";
    } else {
      feedEl.textContent = "FEED: STALE / DEGRADED";
      feedEl.className = "pill pill-danger tabular";
    }
  }
}

function renderTabs(): void {
  const tabs = document.querySelectorAll<HTMLButtonElement>(".asset-tab");
  tabs.forEach((btn) => {
    const sym = btn.dataset.asset as AssetSymbol;
    const isSel = sym === state.selectedAsset;
    btn.setAttribute("aria-selected", isSel ? "true" : "false");
    const sig = state.signals[sym];
    const scoreSpan = btn.querySelector(".tab-score");
    if (scoreSpan && sig) {
      scoreSpan.textContent = `${sig.direction} (${formatSigned(sig.composite_score, 1)})`;
    }
  });

  const blackoutBtn = document.getElementById("blackout-toggle-btn");
  if (blackoutBtn) {
    blackoutBtn.setAttribute("aria-pressed", state.forceBlackout ? "true" : "false");
    blackoutBtn.textContent = state.forceBlackout ? "Blackout Gate: ON" : "Simulate Blackout";
    blackoutBtn.className = state.forceBlackout ? "btn-action btn-warn-active" : "btn-action";
  }
}

function renderSignalVerdict(sig: CompositeSignal): void {
  const banner = document.getElementById("blackout-banner");
  const bannerText = document.getElementById("blackout-reason-text");
  if (banner && bannerText) {
    banner.hidden = !sig.blackout_active;
    bannerText.textContent =
      sig.blackout_reason ?? "High-impact macro window active — new entry signals gated to NEUTRAL.";
  }

  const feedBanner = document.getElementById("feed-warning-banner");
  const feedBannerText = document.getElementById("feed-warning-text");
  if (feedBanner && feedBannerText) {
    const showWarn = Boolean(sig.feed_warning);
    feedBanner.hidden = !showWarn;
    feedBannerText.textContent = sig.feed_warning ?? "";
  }

  const badge = document.getElementById("verdict-direction");
  if (badge) {
    badge.textContent = sig.direction;
    badge.className = `direction-badge ${directionClass(sig.direction)}`;
  }

  const scoreEl = document.getElementById("verdict-score");
  if (scoreEl) {
    scoreEl.textContent = `${formatSigned(sig.composite_score, 2)}`;
  }

  const fill = document.getElementById("score-meter-fill");
  if (fill) {
    const pct = Math.min(Math.abs(sig.composite_score) / 2, 50);
    const left = sig.composite_score >= 0 ? 50 : 50 - pct;
    fill.style.left = `${left}%`;
    fill.style.width = `${pct}%`;
    fill.style.backgroundColor =
      sig.composite_score >= 35
        ? "var(--signal-buy)"
        : sig.composite_score <= -35
          ? "var(--signal-sell)"
          : "var(--signal-neutral)";
  }

  const setKv = (id: string, val: string): void => {
    const node = document.getElementById(id);
    if (node) node.textContent = val;
  };
  setKv("kv-htf-bias", formatSigned(sig.htf_bias, 2));
  setKv("kv-session", sig.session_tag.replaceAll("_", " "));
  setKv("kv-timeframe", state.timeframe);
  setKv("kv-updated", sig.timestamp_utc.slice(11, 19) + " UTC");

  const container = document.getElementById("factor-bars-container");
  if (container) {
    container.replaceChildren();
    const weights = FACTOR_WEIGHTS[sig.asset];
    const entries = Object.entries(sig.factors) as Array<[keyof typeof sig.factors, number]>;
    for (const [key, val] of entries) {
      const row = document.createElement("div");
      row.className = "factor-row";

      const label = document.createElement("span");
      const wPct = Math.round((weights[key] ?? 0.1) * 100);
      label.textContent = `${FACTOR_LABELS[key] ?? key} (${wPct}%)`;

      const track = document.createElement("div");
      track.className = "factor-track";
      const center = document.createElement("div");
      center.className = "factor-center-line";
      const bar = document.createElement("div");
      bar.className = "factor-bar";
      const widthPct = Math.min(Math.abs(val) * 50, 50);
      bar.style.left = val >= 0 ? "50%" : `${50 - widthPct}%`;
      bar.style.width = `${widthPct}%`;
      bar.style.backgroundColor =
        val > 0.05 ? "var(--signal-buy)" : val < -0.05 ? "var(--signal-sell)" : "var(--signal-neutral)";
      track.append(center, bar);

      const num = document.createElement("span");
      num.className = "tabular factor-score";
      num.style.color =
        val > 0.05 ? "var(--signal-buy)" : val < -0.05 ? "var(--signal-sell)" : "var(--ink-secondary)";
      num.textContent = formatSigned(val, 2);

      row.append(label, track, num);
      container.appendChild(row);
    }
  }
}

function renderRiskPanel(sig: CompositeSignal): void {
  const container = document.getElementById("risk-kv-grid");
  if (!container) return;
  container.replaceChildren();

  const items: Array<[string, string]> = [];
  if (sig.risk_plan) {
    const rp = sig.risk_plan;
    items.push(
      ["Entry Level", `$${formatPrice(rp.entry_price)}`],
      ["Stop-Loss (ATR)", `$${formatPrice(rp.stop_loss)}`],
      ["TP1 (40% -> BE)", `$${formatPrice(rp.take_profit_1)}`],
      ["TP2 (40% Target)", `$${formatPrice(rp.take_profit_2)}`],
      ["TP3 (20% Runner)", rp.trailing_stop_rule],
      ["Blended R:R", `1 : ${rp.risk_reward_ratio.toFixed(2)}`],
      ["Effective Risk %", `${rp.suggested_risk_pct.toFixed(2)}%`],
      ["Position Size", `${rp.suggested_position_qty.toFixed(4)} units`],
    );
  } else {
    const lastClose = state.bars.length > 0 ? state.bars[state.bars.length - 1].close : 0;
    const statusText = sig.blackout_active
      ? "BLOCKED (BLACKOUT)"
      : sig.feed_health !== "LIVE_VERIFIED"
        ? `LOCKED (${sig.feed_health})`
        : "STANDBY (NEUTRAL)";
    items.push(
      ["Execution Status", statusText],
      ["Reference Price", lastClose > 0 ? `$${formatPrice(lastClose)}` : "—"],
      ["SMC Structure", sig.smc ? `${sig.smc.bias} (${sig.smc.last_event ?? "RANGE"})` : "—"],
      ["Entry State", sig.entry_state],
    );
  }

  if (state.context) {
    const hrpW = (state.context.hrp_weights[sig.asset] ?? 0.5) * 100;
    items.push(
      ["skfolio HRP Weight", `${hrpW.toFixed(1)}%`],
      ["30d XAU-BTC Corr", formatSigned(state.context.xau_btc_rolling_corr_30d, 2)],
    );
  }

  for (const [k, v] of items) {
    const box = document.createElement("div");
    box.className = "kv-item";
    const lbl = document.createElement("span");
    lbl.className = "kv-label";
    lbl.textContent = k;
    const val = document.createElement("span");
    val.className = "kv-val tabular";
    val.textContent = v;
    box.append(lbl, val);
    container.appendChild(box);
  }
}

function renderTimeMachineAndFirewall(sig: CompositeSignal): void {
  const grid = document.getElementById("timemachine-kv-grid");
  const pill = document.getElementById("tm-verdict-pill");
  const fwList = document.getElementById("firewall-rules-list");
  if (!grid || !pill || !fwList) return;

  grid.replaceChildren();
  fwList.replaceChildren();

  const tm = sig.timemachine;
  if (tm) {
    pill.textContent = tm.verdict.replaceAll("_", " ");
    pill.className =
      tm.verdict === "POSITIVE_EDGE"
        ? "pill pill-live tabular"
        : tm.verdict === "NEGATIVE_EDGE"
          ? "pill pill-danger tabular"
          : "pill pill-warn tabular";

    const cells: Array<[string, string]> = [
      ["P(TP1 First)", `${(tm.prob_tp1_first * 100).toFixed(1)}%`],
      ["P(SL First)", `${(tm.prob_sl_first * 100).toFixed(1)}%`],
      ["P(Still Open)", `${(tm.prob_still_open * 100).toFixed(1)}%`],
      ["Expected R (10k)", `${formatSigned(tm.expected_r, 3)} R`],
    ];
    for (const [k, v] of cells) {
      const box = document.createElement("div");
      box.className = "kv-item";
      const lbl = document.createElement("span");
      lbl.className = "kv-label";
      lbl.textContent = k;
      const val = document.createElement("span");
      val.className = "kv-val tabular";
      val.textContent = v;
      box.append(lbl, val);
      grid.appendChild(box);
    }
  } else {
    pill.textContent = "NO SAMPLE";
    pill.className = "pill tabular";
  }

  const fw = sig.firewall;
  if (fw) {
    const headerLi = document.createElement("li");
    headerLi.className = fw.passed ? "firewall-pass tabular" : "firewall-fail tabular";
    headerLi.textContent = fw.passed
      ? `FIREWALL: ALL 7 CHECKS PASSED (State: ${fw.entry_state})`
      : `FIREWALL BLOCKED (${fw.failed_rules.length} gates) • State: ${fw.entry_state}`;
    fwList.appendChild(headerLi);

    for (const rule of fw.failed_rules) {
      const li = document.createElement("li");
      li.className = "firewall-fail tabular";
      li.textContent = `• ${rule}`;
      fwList.appendChild(li);
    }

    if (fw.orb_signal) {
      const orbLi = document.createElement("li");
      orbLi.className = "tabular";
      orbLi.style.color = "var(--ink-secondary)";
      orbLi.textContent = `Session ORB: ${fw.orb_signal}`;
      fwList.appendChild(orbLi);
    }
  }
}

function renderAgentSynthesis(sig: CompositeSignal): void {
  const regimeEl = document.getElementById("agent-regime-summary");
  const debateBox = document.getElementById("debate-columns-box");
  const bullList = document.getElementById("agent-bull-list");
  const bearList = document.getElementById("agent-bear-list");
  const metaEl = document.getElementById("agent-adjustment-meta");

  if (!regimeEl || !bullList || !bearList || !metaEl) return;
  bullList.replaceChildren();
  bearList.replaceChildren();

  if (!sig.agent_synthesis) {
    if (debateBox) debateBox.hidden = true;
    regimeEl.textContent =
      "Multi-agent synthesis stands by while |S_total| < 35. Click 'Run Deep Analysis Now' for an on-demand Bull/Bear breakdown.";
    metaEl.textContent = "Gate: Standby (0.0 adj)";
    return;
  }

  if (debateBox) debateBox.hidden = false;
  const syn = sig.agent_synthesis;
  regimeEl.textContent = syn.macro_regime_summary;
  metaEl.textContent = `Adj: ${formatSigned(syn.confidence_adjustment, 1)} pts | Invalidation: $${formatPrice(syn.key_invalidation_level)}`;

  for (const point of syn.bull_thesis) {
    const li = document.createElement("li");
    li.textContent = point;
    bullList.appendChild(li);
  }
  for (const point of syn.bear_thesis) {
    const li = document.createElement("li");
    li.textContent = point;
    bearList.appendChild(li);
  }
}

function renderMacroContext(): void {
  const grid = document.getElementById("macro-context-grid");
  if (!grid || !state.context) return;
  grid.replaceChildren();
  const c = state.context;

  const metrics: Array<[string, string]> = [
    ["10Y Real Yield (DFII10)", `${c.real_yield_10y.toFixed(2)}% (${formatSigned(c.real_yield_delta_20d, 2)})`],
    ["Broad USD (DTWEXBGS)", `${c.dxy_broad_index.toFixed(2)} (${formatSigned(c.dxy_roc_20d, 2)}%)`],
    ["2Y/10Y Curve (T10Y2Y)", `${formatSigned(c.yield_curve_10y2y, 2)}% • FedCut ${c.cme_fedwatch_cut_prob_pct.toFixed(0)}%`],
    ["Gold/Silver & CFTC 52w", `XAU/XAG ${c.gold_silver_ratio.toFixed(1)} • COT ${(c.cftc_gold_percentile_52w * 100).toFixed(0)}%`],
    ["US Net Liquidity", `$${c.us_net_liquidity_bn.toLocaleString()}B (${formatSigned(c.us_net_liquidity_roc_28d, 2)}%)`],
    ["Spot BTC ETF (5d)", `$${c.btc_etf_5d_netflow_musd.toFixed(0)}M (z=${formatSigned(c.btc_etf_zscore, 2)})`],
    ["BTC CB Prem / Basis", `${formatSigned(c.btc_coinbase_premium_bps, 1)} bps • ${c.btc_perp_annualized_basis_pct.toFixed(1)}% ann`],
    ["MVRV & 95% CVaR", `MVRV ${c.btc_mvrv_zscore.toFixed(2)} • CVaR ${(c.portfolio_cvar_95 * 100).toFixed(2)}%`],
  ];

  for (const [k, v] of metrics) {
    const box = document.createElement("div");
    box.className = "kv-item";
    const lbl = document.createElement("span");
    lbl.className = "kv-label";
    lbl.textContent = k;
    const val = document.createElement("span");
    val.className = "kv-val tabular";
    val.textContent = v;
    box.append(lbl, val);
    grid.appendChild(box);
  }
}

function renderNewsAndCalendar(): void {
  const newsUl = document.getElementById("news-feed-list");
  if (newsUl) {
    newsUl.replaceChildren();
    for (const item of state.news) {
      const li = document.createElement("li");
      li.className = "feed-item";

      const top = document.createElement("div");
      top.className = "feed-item-top tabular";
      const src = document.createElement("span");
      src.textContent = `${item.source} • ${item.published_utc.slice(11, 16)} UTC`;
      const score = document.createElement("span");
      score.textContent = `FinBERT ${formatSigned(item.sentiment_score, 2)}`;
      score.style.color =
        item.sentiment_score > 0.08
          ? "var(--signal-buy)"
          : item.sentiment_score < -0.08
            ? "var(--signal-sell)"
            : "var(--ink-secondary)";
      top.append(src, score);

      const p = document.createElement("p");
      p.className = "feed-headline";
      if (item.url) {
        const a = document.createElement("a");
        a.className = "feed-link";
        a.href = item.url;
        a.target = "_blank";
        a.rel = "noopener noreferrer";
        a.textContent = item.headline;
        p.appendChild(a);
      } else {
        p.textContent = item.headline;
      }

      li.append(top, p);
      if (item.tags && item.tags.length > 0) {
        const tagRow = document.createElement("div");
        tagRow.className = "tag-row";
        for (const tag of item.tags) {
          const chip = document.createElement("span");
          chip.className = "tag-chip tabular";
          chip.textContent = `#${tag}`;
          tagRow.appendChild(chip);
        }
        li.appendChild(tagRow);
      }
      newsUl.appendChild(li);
    }
  }

  const calBody = document.getElementById("calendar-table-body");
  if (calBody) {
    calBody.replaceChildren();
    for (const ev of state.calendarEvents) {
      const tr = document.createElement("tr");
      const tdName = document.createElement("td");
      tdName.textContent = ev.name;
      const tdSched = document.createElement("td");
      tdSched.className = "tabular";
      tdSched.textContent = ev.scheduled_utc.slice(0, 16).replace("T", " ") + " UTC";
      const tdGate = document.createElement("td");
      tdGate.className = "tabular";
      tdGate.textContent = ev.is_active_now ? "ACTIVE GATE" : "-30m / +15m";
      tdGate.style.color = ev.is_active_now ? "var(--signal-warn)" : "var(--ink-secondary)";
      tr.append(tdName, tdSched, tdGate);
      calBody.appendChild(tr);
    }
  }
}

function renderBacktestTable(): void {
  const tbody = document.getElementById("backtest-table-body");
  if (!tbody) return;
  tbody.replaceChildren();

  for (const sym of ["XAU/USD", "BTC/USDT"] as AssetSymbol[]) {
    const bt = state.backtests[sym];
    if (!bt) continue;
    const tr = document.createElement("tr");
    const sharpeTxt = bt.sharpe_ratio !== null ? bt.sharpe_ratio.toFixed(2) : `N<30 (${bt.total_trades})`;
    const sortinoTxt = bt.sortino_ratio !== null ? bt.sortino_ratio.toFixed(2) : "—";
    const cells = [
      bt.asset,
      sharpeTxt,
      sortinoTxt,
      `${bt.max_drawdown_pct.toFixed(2)}%`,
      `${bt.win_rate.toFixed(1)}%`,
      `${bt.profit_factor.toFixed(2)}`,
      `${formatSigned(bt.rank_ic, 3)}`,
    ];
    cells.forEach((txt, idx) => {
      const td = document.createElement("td");
      if (idx > 0) td.className = "tabular";
      td.textContent = txt;
      tr.appendChild(td);
    });
    tbody.appendChild(tr);
  }
}

function formatIdr(val: number): string {
  const sign = val < 0 ? "-" : "";
  return `${sign}Rp${Math.abs(val).toLocaleString("id-ID", { maximumFractionDigits: 0 })}`;
}

function renderBacktestLab(): void {
  const res = state.labResult;
  const kpiGrid = document.getElementById("lab-kpi-grid");
  const yearlyBody = document.getElementById("lab-yearly-body");
  const tradesBody = document.getElementById("lab-trades-body");
  const sourceMeta = document.getElementById("lab-data-source-meta");
  const eqCanvas = document.getElementById("lab-equity-canvas") as HTMLCanvasElement | null;
  const replayCanvas = document.getElementById("lab-replay-canvas") as HTMLCanvasElement | null;
  const replayMeta = document.getElementById("lab-replay-meta");

  if (!res) {
    if (eqCanvas) renderEquityCurveChart(eqCanvas, [], "IDR");
    if (replayCanvas) renderHistoricalReplayChart(replayCanvas, [], [], null);
    return;
  }

  const s = res.summary;
  if (sourceMeta) {
    sourceMeta.textContent = `${s.asset} ${s.timeframe} • ${s.data_source} • ${s.bars_evaluated.toLocaleString()} bars • ${s.period}`;
  }

  if (kpiGrid) {
    kpiGrid.replaceChildren();
    const kpis: Array<[string, string]> = [
      ["Initial -> Final (IDR)", `${formatIdr(s.initial_balance_idr)} -> ${formatIdr(s.final_balance_idr)}`],
      ["Final Balance (USD)", `$${formatPrice(s.final_balance_usd)}`],
      ["Net Return / CAGR", `${formatSigned(s.net_return_pct, 2)}% / ${formatSigned(s.cagr_pct, 2)}%`],
      ["Win Rate / BEP Rate", `${s.win_rate_pct.toFixed(1)}% / ${s.bep_rate_pct.toFixed(1)}%`],
      ["Profit Factor / E[R]", `${s.profit_factor.toFixed(2)} / ${formatSigned(s.expectancy_r, 3)}R`],
      ["Sharpe / Sortino", `${s.sharpe_ratio.toFixed(2)} / ${s.sortino_ratio.toFixed(2)}`],
      ["Max Drawdown", `${s.max_drawdown_pct.toFixed(2)}%`],
      ["OOS RankIC", formatSigned(s.oos_rank_ic, 4)],
      ["Total Trades", `${s.total_trades}`],
      ["Capital Guard Blocked", `${s.blocked_by_capital_guard}`],
    ];
    for (const [k, v] of kpis) {
      const box = document.createElement("div");
      box.className = "kv-item";
      const lbl = document.createElement("span");
      lbl.className = "kv-label";
      lbl.textContent = k;
      const val = document.createElement("span");
      val.className = "kv-val tabular";
      val.textContent = v;
      box.append(lbl, val);
      kpiGrid.appendChild(box);
    }
  }

  // Render Loss Autopsy & Failure Insights (v5)
  const autopsyGrid = document.getElementById("lab-autopsy-grid");
  const autopsyRecs = document.getElementById("lab-autopsy-recs");
  const autopsyMeta = document.getElementById("lab-autopsy-meta");
  const autopsy = res.loss_autopsy_summary;
  if (autopsyGrid && autopsyRecs && autopsy) {
    autopsyGrid.replaceChildren();
    autopsyRecs.replaceChildren();
    if (autopsyMeta) {
      autopsyMeta.textContent = `${autopsy.total_sl_trades} SL trades analyzed of ${autopsy.total_trades} total`;
    }
    const aCells: Array<[string, string]> = [
      ["Wick Stop-Hunt %", `${autopsy.wick_stophunt_pct.toFixed(1)}%`],
      ["Profit Giveback %", `${autopsy.profit_giveback_pct.toFixed(1)}%`],
      ["Adverse Regime %", `${autopsy.adverse_regime_pct.toFixed(1)}%`],
      ["Spread / Shock %", `${autopsy.spread_or_shock_pct.toFixed(1)}%`],
      ["85th-Pct Win MAE", `${autopsy.p85_winning_mae_r.toFixed(2)} R`],
    ];
    for (const [k, v] of aCells) {
      const box = document.createElement("div");
      box.className = "kv-item";
      const lbl = document.createElement("span");
      lbl.className = "kv-label";
      lbl.textContent = k;
      const val = document.createElement("span");
      val.className = "kv-val tabular";
      val.textContent = v;
      box.append(lbl, val);
      autopsyGrid.appendChild(box);
    }
    for (const rec of autopsy.recommendations) {
      const li = document.createElement("li");
      li.textContent = rec;
      autopsyRecs.appendChild(li);
    }
    const scatterCanvas = document.getElementById("lab-autopsy-scatter-canvas") as HTMLCanvasElement | null;
    if (scatterCanvas) {
      renderAutopsyScatterChart(scatterCanvas, autopsy.scatter_points ?? []);
    }
  }

  if (eqCanvas) {
    renderEquityCurveChart(eqCanvas, res.equity_curve, s.currency);
  }
  if (replayCanvas) {
    renderHistoricalReplayChart(replayCanvas, res.chart_bars, res.trades, state.selectedLabTrade);
  }
  if (replayMeta && state.selectedLabTrade) {
    const t = state.selectedLabTrade;
    replayMeta.textContent = `#${t.trade_id} ${t.side} (${t.exit_reason}) • Entry ${t.entry_price} • SL ${t.sl_price}${t.bep_price ? ` • BEP ${t.bep_price}` : ""}`;
  }

  if (yearlyBody) {
    yearlyBody.replaceChildren();
    for (const [yr, m] of Object.entries(s.yearly_breakdown)) {
      const tr = document.createElement("tr");
      const cells = [
        yr,
        `${m.trades}`,
        `${m.win_rate_pct.toFixed(1)}%`,
        `${m.bep_count}`,
        formatIdr(m.net_pnl_idr),
        `${formatSigned(m.net_return_pct, 2)}%`,
        m.profit_factor.toFixed(2),
        `${m.max_drawdown_pct.toFixed(2)}%`,
      ];
      cells.forEach((txt, idx) => {
        const td = document.createElement("td");
        td.className = "tabular";
        if (idx === 4 || idx === 5) {
          td.style.color = m.net_return_pct >= 0 ? "var(--signal-buy)" : "var(--signal-sell)";
        }
        td.textContent = txt;
        tr.appendChild(td);
      });
      yearlyBody.appendChild(tr);
    }
  }

  if (tradesBody) {
    tradesBody.replaceChildren();
    const filtered = res.trades.filter((t) => {
      if (state.ledgerFilter === "WIN") return t.net_pnl_usd > 0;
      if (state.ledgerFilter === "BEP") return t.bep_triggered || t.exit_reason === "BEP";
      if (state.ledgerFilter === "SL") return t.exit_reason === "SL";
      if (state.ledgerFilter === "LONG") return t.side === "LONG";
      if (state.ledgerFilter === "SHORT") return t.side === "SHORT";
      return true;
    });
    const recentTrades = filtered.slice(-60).reverse();
    for (const t of recentTrades) {
      const tr = document.createElement("tr");
      tr.className =
        state.selectedLabTrade?.trade_id === t.trade_id
          ? "trade-row-clickable trade-row-selected"
          : "trade-row-clickable";
      tr.addEventListener("click", () => {
        state.selectedLabTrade = t;
        renderBacktestLab();
      });

      const cells = [
        `#${t.trade_id}`,
        t.entry_time.slice(0, 16).replace("T", " "),
        t.side,
        t.regime,
        t.exit_reason,
        `${formatSigned(t.r_multiple, 2)}R`,
        formatIdr(t.net_pnl_idr),
      ];
      cells.forEach((txt, idx) => {
        const td = document.createElement("td");
        td.className = "tabular";
        if (idx === 5 || idx === 6) {
          td.style.color = t.net_pnl_usd >= 0 ? "var(--signal-buy)" : "var(--signal-sell)";
        }
        td.textContent = txt;
        tr.appendChild(td);
      });
      tradesBody.appendChild(tr);
    }
  }
}

async function runMultiYearBacktestLab(): Promise<void> {
  const btn = document.getElementById("lab-run-btn") as HTMLButtonElement | null;
  if (btn) {
    btn.disabled = true;
    btn.textContent = "Running 2020–2026...";
  }
  try {
    const assetEl = document.getElementById("lab-asset-select") as HTMLSelectElement | null;
    const tfEl = document.getElementById("lab-tf-select") as HTMLSelectElement | null;
    const curEl = document.getElementById("lab-currency-select") as HTMLSelectElement | null;
    const balEl = document.getElementById("lab-balance-input") as HTMLInputElement | null;
    const fxEl = document.getElementById("lab-fx-input") as HTMLInputElement | null;
    const riskEl = document.getElementById("lab-risk-input") as HTMLInputElement | null;
    const startEl = document.getElementById("lab-start-input") as HTMLInputElement | null;
    const endEl = document.getElementById("lab-end-input") as HTMLInputElement | null;
    const bepEl = document.getElementById("lab-bep-toggle") as HTMLInputElement | null;
    const wfaEl = document.getElementById("lab-wfa-toggle") as HTMLInputElement | null;
    const nanoEl = document.getElementById("lab-nano-toggle") as HTMLInputElement | null;
    const acctTypeEl = document.getElementById("lab-account-type-select") as HTMLSelectElement | null;
    const levEl = document.getElementById("lab-leverage-select") as HTMLSelectElement | null;
    const isCentMicro = (acctTypeEl?.value ?? "CENT_MICRO_1OZ") === "CENT_MICRO_1OZ";
    const parsedLev = Math.min(100.0, Math.max(1.0, Number.parseFloat(levEl?.value || "20") || 20.0));

    const payload = {
      asset: (assetEl?.value ?? "XAU/USD") as AssetSymbol,
      timeframe: (tfEl?.value ?? "1h") as "15m" | "1h" | "4h",
      start_date: startEl?.value || "2020-01-01",
      end_date: endEl?.value || "2026-12-01",
      capital: {
        initial_balance: Math.max(100, Number.parseFloat(balEl?.value || "10000000") || 10_000_000),
        currency: (curEl?.value === "USD" ? "USD" : "IDR") as "IDR" | "USD",
        usd_idr_rate: Math.max(1000, Number.parseFloat(fxEl?.value || "16000") || 16_000),
        risk_per_trade_pct: Math.min(2.0, Math.max(0.25, Number.parseFloat(riskEl?.value || "1.0") || 1.0)),
        max_daily_loss_pct: 2.0,
        max_trades_per_day: 3,
        max_leverage: parsedLev,
        account_type: isCentMicro ? "CENT_NANO" : "STANDARD",
        allow_micro_lot_override: Boolean((nanoEl?.checked ?? true) || isCentMicro),
      },
      bep_rules: {
        enabled: Boolean(bepEl?.checked ?? true),
        trigger_r_multiple: 1.5,
        partial_close_tp1_pct: 0.2,
        partial_close_tp2_pct: 0.4,
        tp2_r_multiple: 3.0,
        bep_atr_buffer: 0.1,
        trailing_enabled: Boolean(bepEl?.checked ?? true),
        time_stop_bars: 28,
      },
      walk_forward: Boolean(wfaEl?.checked ?? true),
    };

    const res = await fetch(`${apiBase()}/api/v1/backtest/run`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (!res.ok) return;
    const data = (await res.json()) as MultiYearBacktestResponse;
    state.labResult = data;
    state.selectedLabTrade = data.trades.length > 0 ? data.trades[data.trades.length - 1] : null;
    renderBacktestLab();
  } catch {
    // Keep existing UI state on transient error
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = "Run Multi-Year Backtest";
    }
  }
}

let latestChartAnnotations: ChartAnnotationsPayload = { zones: [], lines: [], positions: [] };

function renderChartAnalysisStrip(): void {
  const strip = document.getElementById("tv-analysis-strip");
  if (!strip) return;
  strip.replaceChildren();
  const positions = latestChartAnnotations.positions ?? [];
  if (positions.length === 0) {
    const empty = document.createElement("span");
    empty.className = "panel-meta tabular";
    empty.textContent = "Auto-Draw active: monitoring OB / BB / FVG / BSL / SSL / BOS structures in real time...";
    strip.appendChild(empty);
    return;
  }
  for (const pos of positions.slice(-3).reverse()) {
    const btn = document.createElement("button");
    btn.type = "button";
    const isLong = pos.side === "LONG";
    btn.className = `tv-signal-chip tabular ${isLong ? "tv-chip-long" : "tv-chip-short"}`;
    const dt = new Date(pos.t_start * 1000).toISOString().slice(5, 16).replace("T", " ");
    const stTag = (pos as { status?: string }).status ? ` [${(pos as { status?: string }).status}]` : "";
    btn.textContent = `${pos.side}${stTag} • ${pos.entry} • ${dt}`;
    btn.title = pos.reason;
    btn.addEventListener("click", () => jumpTradingViewToTime(pos.t_start));
    strip.appendChild(btn);
  }
}

function renderLiveChart(sig: CompositeSignal): void {
  const tvContainer = document.getElementById("tv-chart-container");
  const canvas = document.getElementById("kline-canvas") as HTMLCanvasElement | null;
  const badge = document.getElementById("chart-history-badge");
  const datasetKey = `${state.selectedAsset}:${state.timeframe}:${state.bars.length}`;

  if (tvContainer && renderTradingViewChart(tvContainer, state.bars, sig.risk_plan, datasetKey, latestChartAnnotations)) {
    tvContainer.hidden = false;
    if (canvas) canvas.hidden = true;
    if (badge) {
      const zc = latestChartAnnotations.zones.length;
      const pc = latestChartAnnotations.positions.length;
      badge.textContent = `${state.bars.length} bars • ${zc} zones • ${pc} setups • Drag left for history`;
    }
    renderChartAnalysisStrip();
    return;
  }
  if (tvContainer) tvContainer.hidden = true;
  if (canvas) {
    canvas.hidden = false;
    renderCandlestickChart(canvas, state.bars, sig.risk_plan, sig.smc);
  }
}

async function fetchRealHistoricalBars(): Promise<void> {
  try {
    const isLongHistory = state.timeframe === "1H" || state.timeframe === "4H" || state.timeframe === "1D";
    const q = new URLSearchParams({
      asset: state.selectedAsset,
      timeframe: state.timeframe,
      limit: isLongHistory ? "8760" : "1000",
    });
    const res = await apiFetch(`/api/v1/chart/history?${q.toString()}`);
    if (!res.ok) return;
    const data = (await res.json()) as {
      locked?: boolean;
      latest_price?: number;
      bars?: Array<ChartOverlayBar & { bb_upper?: number | null; bb_lower?: number | null }>;
      annotations?: ChartAnnotationsPayload;
    };
    const glassEl = document.getElementById("glass-box-paywall");
    if (glassEl && typeof data.locked === "boolean") {
      glassEl.hidden = !data.locked;
    }
    if (data.locked && typeof data.latest_price === "number" && data.latest_price > 0) {
      marketPriceCache[state.selectedAsset] = data.latest_price;
    }
    if (data.annotations) {
      latestChartAnnotations = data.annotations;
    }
    if (Array.isArray(data.bars) && data.bars.length > 0) {
      // Replace cleanly with single-timeframe deduplicated bars (prevents sawtooth EMA interleaving!)
      state.bars = data.bars.map((b) => ({
        timestamp_utc: b.timestamp_utc,
        open: b.open,
        high: b.high,
        low: b.low,
        close: b.close,
        volume: (b as { volume?: number }).volume ?? 1,
        ema_50: b.ema_50 ?? null,
        ema_200: b.ema_200 ?? null,
        supertrend: b.supertrend ?? null,
        vwap: b.vwap ?? null,
        vwap_upper: (b as { vwap_upper?: number | null }).vwap_upper ?? null,
        vwap_lower: (b as { vwap_lower?: number | null }).vwap_lower ?? null,
        bb_upper: b.bb_upper ?? null,
        bb_lower: b.bb_lower ?? null,
      })) as ChartOverlayBar[];
      const sig = state.signals[state.selectedAsset];
      if (sig) renderLiveChart(sig);
    }
  } catch {
    // Fallback gracefully to snapshot bars
  }
}

async function loadKnowledgeArchive(): Promise<void> {
  try {
    const res = await fetch(`${apiBase()}/api/v1/knowledge-archive?limit=12`);
    if (!res.ok) return;
    const data = (await res.json()) as {
      counts?: Record<string, number>;
      knowledge_base?: Array<{ pattern_key: string; title: string; category: string; learned_weight: number }>;
      recent_lessons?: Array<{ asset: string; horizon: string; pattern_key: string; outcome: string; pnl_pct: number; corrective_action: string }>;
    };
    const pill = document.getElementById("archive-counts-pill");
    const grid = document.getElementById("archive-knowledge-grid");
    const list = document.getElementById("archive-lessons-list");
    if (pill && data.counts) {
      pill.textContent = `${data.counts.knowledge_count ?? 0} PLAYBOOKS • ${data.counts.lessons_count ?? 0} LESSONS • ${data.counts.news_count ?? 0} NEWS`;
      pill.className = "pill pill-live tabular";
    }
    if (grid && Array.isArray(data.knowledge_base)) {
      grid.replaceChildren();
      for (const item of data.knowledge_base) {
        const box = document.createElement("div");
        box.className = "kv-item";
        const lbl = document.createElement("span");
        lbl.className = "kv-label";
        lbl.textContent = `${item.category} • ${item.title}`;
        const val = document.createElement("span");
        val.className = "kv-val tabular";
        val.textContent = `Weight ${item.learned_weight.toFixed(2)}x`;
        box.append(lbl, val);
        grid.appendChild(box);
      }
    }
    if (list && Array.isArray(data.recent_lessons)) {
      list.replaceChildren();
      for (const les of data.recent_lessons.slice(0, 8)) {
        const li = document.createElement("li");
        li.className = "feed-item";
        const top = document.createElement("div");
        top.className = "feed-item-top tabular";
        top.textContent = `${les.asset} (${les.horizon}) • ${les.pattern_key.toUpperCase()} • ${les.outcome} (${les.pnl_pct >= 0 ? "+" : ""}${les.pnl_pct.toFixed(2)}%)`;
        const p = document.createElement("p");
        p.className = "feed-headline";
        p.textContent = les.corrective_action;
        li.append(top, p);
        list.appendChild(li);
      }
    }
  } catch {
    // Ignore transient archive fetch errors
  }
}

async function loadAnalysisHistory(): Promise<void> {
  try {
    const res = await fetch(`${apiBase()}/api/v1/analysis-history?limit=30`);
    if (!res.ok) return;
    const data = (await res.json()) as {
      entries?: Array<{
        asset: string;
        horizon: string;
        direction: string;
        pattern_key: string;
        outcome: string;
        pnl_pct: number;
        root_cause: string;
      }>;
    };
    const body = document.getElementById("analysis-history-body");
    const pill = document.getElementById("analysis-history-pill");
    if (!body || !Array.isArray(data.entries)) return;
    body.replaceChildren();
    if (pill) {
      pill.textContent = `${data.entries.length} archived entries`;
    }
    for (const item of data.entries.slice(0, 20)) {
      const tr = document.createElement("tr");
      const cells = [
        `${item.asset} (${item.horizon})`,
        `${item.direction} • ${item.pattern_key.toUpperCase()}`,
        `${item.outcome} (${item.pnl_pct >= 0 ? "+" : ""}${item.pnl_pct.toFixed(2)}%)`,
        item.root_cause,
      ];
      cells.forEach((txt, idx) => {
        const td = document.createElement("td");
        if (idx < 3) td.className = "tabular";
        if (idx === 2) {
          td.style.color = item.outcome === "SL" ? "var(--signal-sell)" : "var(--signal-buy)";
        }
        td.textContent = txt;
        tr.appendChild(td);
      });
      body.appendChild(tr);
    }
  } catch {
    // Ignore transient history fetch errors
  }
}

function renderAll(): void {
  renderConnectionBadge();
  renderTabs();
  const sig = state.signals[state.selectedAsset];
  if (sig) {
    renderSignalVerdict(sig);
    renderRiskPanel(sig);
    renderTimeMachineAndFirewall(sig);
    renderAgentSynthesis(sig);
    renderLiveChart(sig);
  }
  // Update MERIDIX Crypsell Dashboard Cards (Recent Executions, Market Overview, Your Assets Glow)
  renderMeridixDashboardCards();
  renderMacroContext();
  renderNewsAndCalendar();
  renderBacktestTable();
  renderBacktestLab();
}

const marketPriceCache: Partial<Record<AssetSymbol, number>> = {};

const VIEW_TITLES: Record<AppState["activeView"], string> = {
  live: "Dashboard Overview",
  wallet: "My Bot & Non-Custodial Wallet",
  billing: "Subscription Plans & Activation",
  lab: "Backtest & Capital Lab",
  autopsy: "Loss Autopsy",
  ops: "Macro & Calendar",
  admin: "Admin Command Center",
};

const VIEW_PATHS: Record<AppState["activeView"], string> = {
  live: "/app",
  wallet: "/app/wallet",
  billing: "/app/billing",
  lab: "/app/backtest",
  autopsy: "/app/autopsy",
  ops: "/app/macro",
  admin: "/app/admin",
};

function sanitizeStrategyLabel(raw: string): string {
  const up = raw.toUpperCase();
  if (up.includes("LIQ") || up.includes("SWEEP") || up.includes("OB")) return "Liquidity Reversal";
  if (up.includes("SUPERTREND") || up.includes("EMA") || up.includes("TREND")) return "Trend Continuation";
  if (up.includes("RETEST") || up.includes("BREAK") || up.includes("SUPPORT")) return "Structure Retest";
  if (up.includes("DOUBLE") || up.includes("FLAG")) return "Pattern Breakout";
  return "Regime Filter Active";
}

function fmtShortAddr(addr: string): string {
  const clean = addr.trim();
  if (clean.length <= 16) return clean;
  return `${clean.slice(0, 10)}...${clean.slice(-7)}`;
}

function renderMeridixDashboardCards(): void {
  // 1. Single Source of Truth Live Ticker Prices (BUG-02 fix)
  const xauSig = state.signals["XAU/USD"];
  const btcSig = state.signals["BTC/USDT"];
  if (xauSig?.risk_plan?.entry_price) marketPriceCache["XAU/USD"] = xauSig.risk_plan.entry_price;
  if (btcSig?.risk_plan?.entry_price) marketPriceCache["BTC/USDT"] = btcSig.risk_plan.entry_price;
  if (state.bars.length > 0) {
    marketPriceCache[state.selectedAsset] = state.bars[state.bars.length - 1].close;
  }

  const xauPriceEl = document.getElementById("ticker-xau-price");
  const btcPriceEl = document.getElementById("ticker-btc-price");
  if (xauPriceEl && marketPriceCache["XAU/USD"]) {
    xauPriceEl.textContent = `$${formatPrice(marketPriceCache["XAU/USD"])}`;
  }
  if (btcPriceEl && marketPriceCache["BTC/USDT"]) {
    btcPriceEl.textContent = `$${formatPrice(marketPriceCache["BTC/USDT"])}`;
  }

  // 2. Market Overview Table (Bottom-Left Card — numeric prices + clean strategy names)
  const mBody = document.getElementById("meridix-market-body");
  if (mBody) {
    mBody.replaceChildren();
    const rows: Array<{ sym: AssetSymbol; name: string; sig?: CompositeSignal }> = [
      { sym: "BTC/USDT", name: "BTC-PERP", sig: btcSig },
      { sym: "XAU/USD", name: "PAXG-PERP (Gold)", sig: xauSig },
    ];
    for (const item of rows) {
      const tr = document.createElement("tr");
      const cachedPx = marketPriceCache[item.sym];
      const priceTxt = cachedPx ? `$${formatPrice(cachedPx)}` : "—";
      const biasTxt = item.sig ? formatSigned(item.sig.htf_bias, 2) : "0.00";
      const dirTxt = item.sig ? item.sig.direction : "NEUTRAL";

      const cells = [
        `${item.sym} • ${item.name}`,
        priceTxt,
        biasTxt,
        "Meridix Adaptive Core",
        dirTxt,
      ];
      cells.forEach((txt, idx) => {
        const td = document.createElement("td");
        if (idx > 0) td.className = "tabular";
        if (idx === 2 && item.sig) {
          td.style.color = item.sig.htf_bias >= 0 ? "var(--signal-buy)" : "var(--signal-sell)";
        }
        if (idx === 4 && item.sig) {
          td.style.color =
            item.sig.direction.includes("BUY")
              ? "var(--signal-buy)"
              : item.sig.direction.includes("SELL")
                ? "var(--signal-sell)"
                : "var(--ink-secondary)";
        }
        td.textContent = txt;
        tr.appendChild(td);
      });

      const tdBtn = document.createElement("td");
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "btn-mint";
      btn.textContent = "Trade";
      btn.addEventListener("click", () => {
        if (state.selectedAsset !== item.sym) {
          state.selectedAsset = item.sym;
          void loadAssetSpecificViews().then(() => fetchRealHistoricalBars());
        }
      });
      tdBtn.appendChild(btn);
      tr.appendChild(tdBtn);
      mBody.appendChild(tr);
    }
  }

  // 3. Real Equity Curve (populated live from /api/v1/meridix/paper/portfolio)
  if (_lastPaperPortfolio) {
    renderRealAssetsAndExecutions(_lastPaperPortfolio);
  }
}

interface PaperPortfolioPayload {
  mode?: string;
  paper_enabled?: boolean;
  initial_balance_usd: number;
  cash_balance_usd: number;
  unrealized_pnl_usd: number;
  equity_usd: number;
  return_pct: number;
  total_closed_trades: number;
  open_positions_count: number;
  win_rate_pct: number;
  equity_curve: Array<{ label: string; value: number }>;
  recent_executions: Array<{
    asset: string;
    side: string;
    state: string;
    entry_price: number;
    mark_price?: number;
    unrealized_pnl_usd?: number;
    realized_pnl_usd?: number;
    exit_reason?: string | null;
    opened_at?: string;
  }>;
}

let _lastPaperPortfolio: PaperPortfolioPayload | null = null;

function renderRealAssetsAndExecutions(p: PaperPortfolioPayload): void {
  _lastPaperPortfolio = p;
  const valEl = document.getElementById("meridix-assets-value");
  const pctEl = document.getElementById("meridix-assets-pct");
  const metaEl = document.getElementById("meridix-assets-meta");
  const glowCanvas = document.getElementById("meridix-equity-glow-canvas") as HTMLCanvasElement | null;

  if (valEl) {
    valEl.textContent = `$${p.equity_usd.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
  }
  if (pctEl) {
    const sign = p.return_pct > 0 ? "+" : "";
    const arrow = p.return_pct > 0 ? " ↗" : p.return_pct < 0 ? " ↘" : "";
    pctEl.textContent = `${sign}${p.return_pct.toFixed(2)}%${arrow}`;
    pctEl.style.color = p.return_pct >= 0 ? "var(--signal-buy)" : "var(--signal-sell)";
  }
  if (metaEl) {
    const uSign = p.unrealized_pnl_usd >= 0 ? "+" : "";
    metaEl.textContent = `Start $${p.initial_balance_usd.toFixed(0)} • Open ${p.open_positions_count} (${uSign}$${p.unrealized_pnl_usd.toFixed(2)}) • Closed ${p.total_closed_trades} • WR ${p.win_rate_pct.toFixed(0)}%`;
  }
  if (glowCanvas && Array.isArray(p.equity_curve) && p.equity_curve.length >= 2) {
    renderMeridixEquityGlowChart(glowCanvas, p.equity_curve);
  }

  const execList = document.getElementById("meridix-recent-exec-list");
  if (execList) {
    execList.innerHTML = "";
    if (!p.recent_executions || p.recent_executions.length === 0) {
      const empty = document.createElement("div");
      empty.className = "panel-meta";
      empty.textContent = "Paper Forward-Test 24/7 active — waiting for first live BUY/SELL signal on BTC/USDT or XAU/USD.";
      execList.appendChild(empty);
    } else {
      for (const pos of p.recent_executions.slice(0, 6)) {
        const row = document.createElement("div");
        row.className = "exec-item";
        const isClosed = pos.state === "CLOSED";
        const pnl = isClosed ? Number(pos.realized_pnl_usd ?? 0) : Number(pos.unrealized_pnl_usd ?? 0);
        const pnlSign = pnl >= 0 ? "+" : "";
        const left = document.createElement("div");
        const title = document.createElement("strong");
        title.textContent = `${pos.asset} ${pos.side}`;
        const sub = document.createElement("div");
        sub.className = "panel-meta tabular";
        sub.textContent = `${isClosed ? (pos.exit_reason || "CLOSED") : pos.state} • Entry $${Number(pos.entry_price).toFixed(2)}`;
        left.appendChild(title);
        left.appendChild(sub);

        const right = document.createElement("span");
        right.className = "tabular";
        right.style.fontWeight = "700";
        right.style.color = pnl >= 0 ? "var(--signal-buy)" : "var(--signal-sell)";
        right.textContent = `${pnlSign}$${pnl.toFixed(2)}`;
        row.appendChild(left);
        row.appendChild(right);
        execList.appendChild(row);
      }
    }
  }
}

async function loadPaperPortfolio(): Promise<void> {
  try {
    const res = await apiFetch("/api/v1/meridix/paper/portfolio");
    if (!res.ok) return;
    const data = (await res.json()) as PaperPortfolioPayload;
    renderRealAssetsAndExecutions(data);
  } catch {
    // Keep last known portfolio state
  }
}

function authHeaders(): Record<string, string> {
  const token = window.localStorage.getItem("meridix_access_token") ?? "";
  return token ? { Authorization: `Bearer ${token}` } : {};
}

function openAuthModal(mode: "signin" | "signup" = "signin"): void {
  const modal = document.getElementById("meridix-auth-modal");
  const titleEl = document.getElementById("auth-modal-title");
  const submitBtn = document.getElementById("auth-submit-btn");
  const tabIn = document.getElementById("auth-tab-signin");
  const tabUp = document.getElementById("auth-tab-signup");
  const form = document.getElementById("meridix-auth-form") as HTMLFormElement | null;
  if (form) form.dataset.mode = mode;
  if (titleEl) titleEl.textContent = mode === "signup" ? "Create MERIDIX Account" : "Sign In to MERIDIX";
  if (submitBtn) submitBtn.textContent = mode === "signup" ? "Create Account" : "Sign In";
  if (tabIn) tabIn.setAttribute("aria-selected", String(mode === "signin"));
  if (tabUp) tabUp.setAttribute("aria-selected", String(mode === "signup"));
  if (modal) modal.hidden = false;
}

function closeAuthModal(): void {
  const modal = document.getElementById("meridix-auth-modal");
  if (modal) modal.hidden = true;
}

async function apiFetch(path: string, init: RequestInit = {}, promptOn401 = false): Promise<Response> {
  const token = await ensureFreshAccessToken();
  const mergedHeaders = new Headers(init.headers ?? {});
  if (token) mergedHeaders.set("Authorization", `Bearer ${token}`);
  let res = await fetch(`${apiBase()}${path}`, { ...init, headers: mergedHeaders });
  if (res.status === 401 && token) {
    const refreshed = await refreshAuthSession();
    if (refreshed?.access_token) {
      mergedHeaders.set("Authorization", `Bearer ${refreshed.access_token}`);
      res = await fetch(`${apiBase()}${path}`, { ...init, headers: mergedHeaders });
    } else if (promptOn401) {
      openAuthModal("signin");
    }
  } else if (res.status === 401 && promptOn401) {
    openAuthModal("signin");
  }
  return res;
}

interface MeProfilePayload {
  email?: string;
  role?: string;
  wallet_address?: string;
  subscription_active?: boolean;
  wallet_connected?: boolean;
  agent_verified?: boolean;
  builder_fee_approved?: boolean;
  bot_enabled?: boolean;
  bot_status_label?: string;
  network?: string;
}

function setStatusPill(el: HTMLElement | null, text: string, tone: "live" | "warn" | "danger"): void {
  if (!el) return;
  el.textContent = text;
  el.className = `pill pill-${tone} tabular`;
}

function renderAuthProfileChrome(me: MeProfilePayload | null): void {
  const openBtn = document.getElementById("open-auth-modal-btn");
  const profileChip = document.getElementById("profile-chip");
  const avatarEl = document.getElementById("profile-avatar");
  const nameEl = document.getElementById("profile-name");
  const walletEl = document.getElementById("profile-wallet");
  const sidebarWalletEl = document.getElementById("sidebar-wallet-address");
  const adminTab = document.getElementById("nav-tab-admin");
  const blackoutBtn = document.getElementById("blackout-toggle-btn");
  const glassBox = document.getElementById("glass-box-paywall");
  const sidebarBotBadge = document.getElementById("sidebar-bot-badge");
  const ksPill = document.getElementById("meridix-ks-pill");
  const botCfgPill = document.getElementById("bot-cfg-status-pill");
  const readySub = document.getElementById("ready-sub-pill");
  const readyAgent = document.getElementById("ready-agent-pill");
  const readyFee = document.getElementById("ready-fee-pill");
  const billingPill = document.getElementById("billing-current-pill");

  if (!me) {
    if (openBtn) openBtn.hidden = false;
    if (profileChip) profileChip.hidden = true;
    if (sidebarWalletEl) sidebarWalletEl.textContent = "Wallet Not Connected";
    if (adminTab) adminTab.hidden = true;
    if (blackoutBtn) blackoutBtn.hidden = true;
    if (glassBox) glassBox.hidden = false;
    setStatusPill(sidebarBotBadge, "LOCKED", "warn");
    setStatusPill(ksPill, "LOCKED", "warn");
    setStatusPill(botCfgPill, "LOCKED", "warn");
    setStatusPill(readySub, "LOCKED", "warn");
    setStatusPill(readyAgent, "PENDING", "warn");
    setStatusPill(readyFee, "PENDING", "warn");
    setStatusPill(billingPill, "NO ACTIVE PLAN", "warn");
    return;
  }

  const isAdmin = me.role === "SUPER_ADMIN";
  const subActive = Boolean(me.subscription_active);
  const shortWallet =
    me.wallet_address && me.wallet_address.length >= 12
      ? `${me.wallet_address.slice(0, 6)}...${me.wallet_address.slice(-4)}`
      : "Wallet Not Connected";
  if (openBtn) openBtn.hidden = true;
  if (profileChip) profileChip.hidden = false;
  if (avatarEl) avatarEl.textContent = (me.email || me.role || "U").slice(0, 1).toUpperCase();
  if (nameEl) nameEl.textContent = me.email ? `${me.email} (${me.role || "TRADER_FREE"})` : (me.role || "TRADER_FREE");
  if (walletEl) walletEl.textContent = shortWallet;
  if (sidebarWalletEl) sidebarWalletEl.textContent = shortWallet;
  if (adminTab) adminTab.hidden = !isAdmin;
  if (blackoutBtn) blackoutBtn.hidden = !isAdmin;
  if (glassBox) glassBox.hidden = subActive;
  if (!isAdmin && window.location.pathname.includes("/admin")) {
    window.history.replaceState({}, "", "/app");
  }

  const label = me.bot_status_label || (subActive ? "WALLET REQUIRED" : "LOCKED");
  const tone: "live" | "warn" = label === "ACTIVE 24/7" ? "live" : "warn";
  setStatusPill(sidebarBotBadge, label === "ACTIVE 24/7" ? "ON" : label, tone);
  setStatusPill(ksPill, label, tone);
  setStatusPill(botCfgPill, label, tone);
  setStatusPill(readySub, subActive ? "✓ ACTIVE" : "LOCKED", subActive ? "live" : "warn");
  setStatusPill(readyAgent, me.agent_verified ? "✓ VERIFIED" : "PENDING", me.agent_verified ? "live" : "warn");
  setStatusPill(readyFee, me.builder_fee_approved ? "✓ APPROVED" : "PENDING", me.builder_fee_approved ? "live" : "warn");
  setStatusPill(billingPill, subActive ? "SUBSCRIPTION ACTIVE" : "NO ACTIVE PLAN", subActive ? "live" : "warn");
}

async function refreshHyperliquidBalance(): Promise<void> {
  const balPill = document.getElementById("ready-bal-pill");
  const depLink = document.getElementById("hl-deposit-link") as HTMLAnchorElement | null;
  const net = (document.getElementById("wallet-network-select") as HTMLSelectElement | null)?.value ?? "HYPERLIQUID_TESTNET";
  try {
    const res = await apiFetch(`/api/v1/meridix/wallet/balance?network=${encodeURIComponent(net)}`);
    if (!res.ok) return;
    const d = (await res.json()) as { account_value_usd?: number; deposit_required?: boolean; deposit_url?: string };
    const val = Number(d.account_value_usd ?? 0);
    setStatusPill(balPill, `$${val.toFixed(2)}`, d.deposit_required ? "warn" : "live");
    if (depLink && d.deposit_url) depLink.href = d.deposit_url;
  } catch {
    // Ignore transient network errors
  }
}

async function loadMeridixPlatformOverview(): Promise<void> {
  try {
    const meRes = await apiFetch("/api/v1/meridix/me");
    if (meRes.ok) {
      const me = (await meRes.json()) as MeProfilePayload;
      renderAuthProfileChrome(me);
      if (me.wallet_connected) void refreshHyperliquidBalance();
      void loadPaperPortfolio();
    } else {
      renderAuthProfileChrome(null);
      return;
    }

    const res = await apiFetch("/api/v1/meridix/overview");
    if (!res.ok) return;
    const data = (await res.json()) as {
      builder_wallet?: string;
      kill_switch?: { active: boolean; reason: string };
      bot_config?: { bot_enabled: boolean; strategy_mode: string; risk_per_trade_pct: number; max_leverage: number };
      stats?: { total_users: number; active_bots: number; total_builder_fee_usd: number };
      revenue?: { subscription_usd: number; builder_fee_usd: number; total_usd: number };
      supabase?: { mode: string };
      recent_lessons?: Array<{ asset: string; horizon: string; direction: string; pattern_key: string; outcome: string; pnl_pct: number }>;
    };

    const ksActive = Boolean(data.kill_switch?.active);
    const ksPill = document.getElementById("meridix-ks-pill");
    const adminBadge = document.getElementById("admin-ks-badge");
    if (ksPill) {
      ksPill.textContent = ksActive ? "KILL-SWITCH HALT" : "BOTS ACTIVE";
      ksPill.className = ksActive ? "pill pill-danger tabular" : "pill pill-live tabular";
    }
    if (adminBadge) {
      adminBadge.textContent = ksActive ? "HALTED" : "NORMAL";
      adminBadge.className = ksActive ? "pill pill-danger tabular" : "pill pill-live tabular";
    }

    const botBadge = document.getElementById("sidebar-bot-badge");
    if (botBadge && data.bot_config) {
      botBadge.textContent = data.bot_config.bot_enabled ? "ON" : "OFF";
    }

    // Recent Executions (Top-Right Crypsell Stacked Cards — falls back to live chart setups if archive empty)
    const list = document.getElementById("meridix-recent-list");
    if (list) {
      const items =
        Array.isArray(data.recent_lessons) && data.recent_lessons.length > 0
          ? data.recent_lessons.slice(0, 5)
          : latestChartAnnotations.positions.slice(-5).reverse().map((p) => ({
              asset: state.selectedAsset,
              horizon: state.timeframe,
              direction: p.side,
              pattern_key: p.reason.split("+")[0]?.trim() || "SMC",
              outcome: (p as { status?: string }).status ?? "LIVE",
              pnl_pct: (p as { status?: string }).status === "SL" ? -5.0 : 12.5,
            }));
      list.replaceChildren();
      for (const les of items) {
        const li = document.createElement("li");
        const isLoss = les.outcome === "SL" || les.pnl_pct < 0;
        li.className = `recent-tx-card ${isLoss ? "recent-tx-loss" : "recent-tx-win"}`;
        const left = document.createElement("div");
        left.className = "recent-tx-left";
        const meta = document.createElement("div");
        const title = document.createElement("div");
        title.className = "recent-tx-title";
        title.textContent = `${les.asset} ${les.direction}`;
        const sub = document.createElement("div");
        sub.className = "recent-tx-sub";
        sub.textContent = `${les.horizon.replaceAll("_", " ")} • ${sanitizeStrategyLabel(les.pattern_key)}`;
        meta.append(title, sub);
        left.append(meta);

        const right = document.createElement("div");
        right.className = "recent-tx-right";
        const amt = document.createElement("div");
        amt.className = "recent-tx-title";
        amt.style.color = les.outcome === "SL" ? "var(--signal-sell)" : "var(--signal-buy)";
        amt.textContent = `${les.pnl_pct >= 0 ? "+" : ""}${les.pnl_pct.toFixed(2)}%`;
        const st = document.createElement("div");
        st.className = "recent-tx-sub";
        st.textContent = les.outcome;
        right.append(amt, st);
        li.append(left, right);
        list.appendChild(li);
      }
    }

    // Admin Hybrid Revenue, Supabase & Stats Grid
    const adminGrid = document.getElementById("admin-stats-grid");
    if (adminGrid && data.stats) {
      adminGrid.replaceChildren();
      const subRev = Number(data.revenue?.subscription_usd ?? 0);
      const bldRev = Number(data.revenue?.builder_fee_usd ?? data.stats.total_builder_fee_usd ?? 0);
      const rows: Array<[string, string]> = [
        ["Builder Wallet", fmtShortAddr(data.builder_wallet ?? "0xdefBde7C8Fbf4b48f940566Cb5fC262347Fa089F")],
        ["Registered Users / Active Bots", `${data.stats.total_users ?? 1} / ${data.stats.active_bots ?? 1}`],
        ["Subscription Revenue", `$${subRev.toFixed(2)}`],
        ["Builder Fee Revenue", `$${bldRev.toFixed(4)}`],
        ["Supabase Sync", data.supabase?.mode ?? "LOCAL_SQLITE_ONLY"],
        ["Perps Guards", "Isolated • BTC≤5x • PAXG≤10x"],
      ];
      for (const [k, v] of rows) {
        const box = document.createElement("div");
        box.className = "kv-item";
        const lbl = document.createElement("span");
        lbl.className = "kv-label";
        lbl.textContent = k;
        const val = document.createElement("span");
        val.className = "kv-val tabular";
        val.textContent = v;
        box.append(lbl, val);
        adminGrid.appendChild(box);
      }
    }
  } catch {
    // Keep existing UI state
  }
}

function bindEvents(): void {
  const grantProBtn = document.getElementById("admin-grant-pro-btn");
  grantProBtn?.addEventListener("click", async () => {
    const out = document.getElementById("admin-grant-status");
    try {
      const res = await fetch(`${apiBase()}/api/v1/meridix/admin/grant-pro`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ user_id: "owner-super-admin", days: 30, amount_usd: 29.0, provider: "ADMIN_TESTNET", actor_role: "SUPER_ADMIN" }),
      });
      const payload = (await res.json()) as { current_period_end?: string; detail?: string };
      if (out) {
        out.textContent = res.ok
          ? `PRO ACTIVE until ${String(payload.current_period_end ?? "").slice(0, 10)}`
          : `Denied: ${payload.detail ?? res.status}`;
      }
      await loadMeridixPlatformOverview();
    } catch {
      if (out) out.textContent = "Failed to grant Pro subscription.";
    }
  });

  const liveTfSelect = document.getElementById("timeframe-select") as HTMLSelectElement | null;
  if (liveTfSelect) {
    liveTfSelect.addEventListener("change", () => {
      state.timeframe = liveTfSelect.value;
      const kvTf = document.getElementById("kv-timeframe");
      if (kvTf) kvTf.textContent = state.timeframe;
      void fetchRealHistoricalBars();
    });
  }

  const tabs = Array.from(document.querySelectorAll<HTMLButtonElement>(".asset-tab"));
  tabs.forEach((btn, index) => {
    btn.addEventListener("click", () => {
      const asset = btn.dataset.asset as AssetSymbol | undefined;
      if (asset && asset !== state.selectedAsset) {
        state.selectedAsset = asset;
        void loadAssetSpecificViews().then(() => fetchRealHistoricalBars());
      }
    });

    btn.addEventListener("keydown", (ev) => {
      if (ev.key === "ArrowRight" || ev.key === "ArrowLeft") {
        ev.preventDefault();
        const nextIdx = (index + (ev.key === "ArrowRight" ? 1 : tabs.length - 1)) % tabs.length;
        const nextBtn = tabs[nextIdx];
        nextBtn.focus();
        nextBtn.click();
      }
    });
  });

  const tfSelect = document.getElementById("timeframe-select") as HTMLSelectElement | null;
  tfSelect?.addEventListener("change", () => {
    state.timeframe = tfSelect.value;
    void recalculateSignals();
  });

  const recalcForm = document.getElementById("risk-controls-form") as HTMLFormElement | null;
  recalcForm?.addEventListener("submit", (ev) => {
    ev.preventDefault();
    const eqInput = document.getElementById("equity-input") as HTMLInputElement | null;
    const riskInput = document.getElementById("risk-pct-input") as HTMLInputElement | null;
    if (eqInput) {
      const parsedEq = Number.parseFloat(eqInput.value);
      if (Number.isFinite(parsedEq) && parsedEq >= 100) {
        state.equityUsd = parsedEq;
      }
    }
    if (riskInput) {
      const parsedRisk = Number.parseFloat(riskInput.value);
      if (Number.isFinite(parsedRisk)) {
        state.riskPct = Math.min(Math.max(parsedRisk, 0.5), 1.0);
        riskInput.value = state.riskPct.toFixed(2);
      }
    }
    void recalculateSignals();
  });

  const blackoutBtn = document.getElementById("blackout-toggle-btn");
  blackoutBtn?.addEventListener("click", () => {
    state.forceBlackout = !state.forceBlackout;
    void recalculateSignals();
  });

  const deepAnalysisBtn = document.getElementById("deep-analysis-btn");
  deepAnalysisBtn?.addEventListener("click", () => {
    void runOnDemandDeepAnalysis();
  });

  // Capital & Backtest Lab bindings (v3)
  const labForm = document.getElementById("backtest-lab-form") as HTMLFormElement | null;
  labForm?.addEventListener("submit", (ev) => {
    ev.preventDefault();
    void runMultiYearBacktestLab();
  });

  const labRiskSlider = document.getElementById("lab-risk-input") as HTMLInputElement | null;
  const labRiskLabel = document.getElementById("lab-risk-label");
  labRiskSlider?.addEventListener("input", () => {
    if (labRiskLabel) {
      labRiskLabel.textContent = `${Number.parseFloat(labRiskSlider.value).toFixed(1)}%`;
    }
  });

  const labCurSelect = document.getElementById("lab-currency-select") as HTMLSelectElement | null;
  const labBalInput = document.getElementById("lab-balance-input") as HTMLInputElement | null;
  labCurSelect?.addEventListener("change", () => {
    if (!labBalInput) return;
    if (labCurSelect.value === "USD" && Number.parseFloat(labBalInput.value) >= 100_000) {
      labBalInput.value = "1000";
    } else if (labCurSelect.value === "IDR" && Number.parseFloat(labBalInput.value) < 100_000) {
      labBalInput.value = "10000000";
    }
  });

  const presetBtns = Array.from(document.querySelectorAll<HTMLButtonElement>(".lab-preset-btn"));
  presetBtns.forEach((btn) => {
    btn.addEventListener("click", () => {
      const startEl = document.getElementById("lab-start-input") as HTMLInputElement | null;
      const endEl = document.getElementById("lab-end-input") as HTMLInputElement | null;
      if (!startEl || !endEl) return;
      const rng = btn.dataset.range;
      endEl.value = "2026-12-01";
      if (rng === "1Y") startEl.value = "2025-12-01";
      else if (rng === "3Y") startEl.value = "2023-12-01";
      else if (rng === "5Y") startEl.value = "2021-12-01";
      else startEl.value = "2020-01-01";
      void runMultiYearBacktestLab();
    });
  });

  // 6-View MERIDIX Sidebar Navigation + Dynamic Page Title & /app/* Routing (BUG-04 fix)
  const navTabBtns = Array.from(document.querySelectorAll<HTMLButtonElement>(".nav-tab-btn"));
  const switchWorkspaceView = (view: AppState["activeView"], pushUrl = true): void => {
    state.activeView = view;
    navTabBtns.forEach((b) => b.setAttribute("aria-selected", String(b.dataset.view === view)));
    (["live", "wallet", "billing", "lab", "autopsy", "ops", "admin"] as const).forEach((v) => {
      const panel = document.getElementById(`view-${v}`);
      if (panel) panel.hidden = v !== view;
    });
    const heading = document.getElementById("page-heading-title");
    if (heading) heading.textContent = VIEW_TITLES[view] ?? "Dashboard Overview";
    if (pushUrl && window.location.pathname.startsWith("/app")) {
      const targetPath = VIEW_PATHS[view] ?? "/app";
      if (window.location.pathname !== targetPath) {
        window.history.pushState({ view }, "", targetPath);
      }
    }
    requestAnimationFrame(() => renderAll());
  };
  navTabBtns.forEach((btn) => {
    btn.addEventListener("click", () => {
      const view = (btn.dataset.view ?? "live") as AppState["activeView"];
      switchWorkspaceView(view, true);
    });
  });

  // Hydrate initial view from /app/* route or ?mode=paper / ?plan=pro query params
  const initPath = window.location.pathname.toLowerCase();
  const initParams = new URLSearchParams(window.location.search);
  if (initPath.includes("/billing")) {
    switchWorkspaceView("billing", false);
  } else if (initPath.includes("/wallet") || initParams.has("plan")) {
    switchWorkspaceView("wallet", false);
  } else if (initPath.includes("/backtest")) {
    switchWorkspaceView("lab", false);
  } else if (initPath.includes("/autopsy")) {
    switchWorkspaceView("autopsy", false);
  } else if (initPath.includes("/macro")) {
    switchWorkspaceView("ops", false);
  } else if (initPath.includes("/admin")) {
    switchWorkspaceView("admin", false);
  }
  if (initParams.get("mode") === "paper") {
    const ksPill = document.getElementById("meridix-ks-pill");
    if (ksPill) ksPill.textContent = "PAPER SIMULATOR";
  }

  const glassUpgradeBtn = document.getElementById("glass-box-upgrade-btn");
  if (glassUpgradeBtn) glassUpgradeBtn.addEventListener("click", () => switchWorkspaceView("billing", true));

  const refreshBalBtn = document.getElementById("refresh-hl-balance-btn");
  if (refreshBalBtn) refreshBalBtn.addEventListener("click", () => void refreshHyperliquidBalance());

  const bindPaperResetBtn = (btnId: string, amountUsd: number): void => {
    const btn = document.getElementById(btnId);
    if (!btn) return;
    btn.addEventListener("click", () => {
      void (async () => {
        const res = await apiFetch(
          "/api/v1/meridix/paper/configure",
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ initial_balance_usd: amountUsd, paper_enabled: true, reset: true }),
          },
          true
        );
        if (res.ok) await loadPaperPortfolio();
      })();
    });
  };
  bindPaperResetBtn("paper-set-100-btn", 100);
  bindPaperResetBtn("paper-set-1000-btn", 1000);

  const testnetPassBtn = document.getElementById("activate-testnet-pass-btn") as HTMLButtonElement | null;
  if (testnetPassBtn) {
    testnetPassBtn.addEventListener("click", () => {
      const st = document.getElementById("billing-action-status");
      void (async () => {
        if (st) st.textContent = "Activating 30-Day Testnet Beta Pass...";
        const res = await apiFetch("/api/v1/meridix/billing/activate-testnet-pass", { method: "POST" }, true);
        if (res.ok) {
          if (st) st.textContent = "✓ Testnet Beta Pass Activated (30 Days)! Unlocking dashboard...";
          await loadMeridixPlatformOverview();
          void fetchHistoricalChart();
          switchWorkspaceView("wallet", true);
        } else {
          const err = (await res.json().catch(() => ({}))) as { detail?: string };
          if (st) st.textContent = String(err.detail || "Sign In first to activate Testnet Pass.");
        }
      })();
    });
  }

  // Supabase Auth Modal & OAuth Hash Callback
  consumeOAuthCallbackHash();
  const openAuthBtn = document.getElementById("open-auth-modal-btn");
  const closeAuthBtn = document.getElementById("close-auth-modal-btn");
  const paperDemoBtn = document.getElementById("auth-paper-demo-btn");
  const signOutBtn = document.getElementById("sign-out-btn");
  const authGoogleBtn = document.getElementById("auth-google-btn");
  const authForm = document.getElementById("meridix-auth-form") as HTMLFormElement | null;
  const authStatusEl = document.getElementById("auth-modal-status");
  const authTabIn = document.getElementById("auth-tab-signin");
  const authTabUp = document.getElementById("auth-tab-signup");

  if (openAuthBtn) openAuthBtn.addEventListener("click", () => openAuthModal("signin"));
  if (closeAuthBtn) closeAuthBtn.addEventListener("click", () => closeAuthModal());
  if (paperDemoBtn) paperDemoBtn.addEventListener("click", () => closeAuthModal());
  if (authTabIn) authTabIn.addEventListener("click", () => openAuthModal("signin"));
  if (authTabUp) authTabUp.addEventListener("click", () => openAuthModal("signup"));
  if (signOutBtn) {
    signOutBtn.addEventListener("click", () => {
      void (async () => {
        await logoutSession();
        renderAuthProfileChrome(null);
      })();
    });
  }
  if (authGoogleBtn) {
    authGoogleBtn.addEventListener("click", () => {
      void loginWithGoogle().catch((err: unknown) => {
        if (authStatusEl) authStatusEl.textContent = String(err instanceof Error ? err.message : err);
      });
    });
  }
  if (authForm) {
    authForm.addEventListener("submit", (ev) => {
      ev.preventDefault();
      const mode = authForm.dataset.mode === "signup" ? "signup" : "signin";
      const email = (document.getElementById("auth-email-input") as HTMLInputElement | null)?.value ?? "";
      const password = (document.getElementById("auth-password-input") as HTMLInputElement | null)?.value ?? "";
      if (password.length < 8) {
        if (authStatusEl) authStatusEl.textContent = "Password must be at least 8 characters.";
        return;
      }
      if (authStatusEl) authStatusEl.textContent = mode === "signup" ? "Creating account..." : "Signing in...";
      void (async () => {
        try {
          if (mode === "signup") {
            const res = await registerWithEmail(email, password);
            if (res.needsConfirmation) {
              if (authStatusEl) authStatusEl.textContent = "Account created! Check your email to confirm, then Sign In.";
              return;
            }
          } else {
            await loginWithEmail(email, password);
          }
          if (authStatusEl) authStatusEl.textContent = "Authenticated! Loading workspace...";
          closeAuthModal();
          await loadMeridixPlatformOverview();
        } catch (err: unknown) {
          if (authStatusEl) authStatusEl.textContent = String(err instanceof Error ? err.message : err);
        }
      })();
    });
  }

  // MERIDIX Interactive 3-Step Non-Custodial Wallet Wizard (EIP-6963 + EIP-191 + Hyperliquid EIP-712)
  const providerListEl = document.getElementById("wallet-provider-list");
  const step1Btn = document.getElementById("wizard-step1-btn") as HTMLButtonElement | null;
  const step2Btn = document.getElementById("wizard-step2-btn") as HTMLButtonElement | null;
  const step3Btn = document.getElementById("wizard-step3-btn") as HTMLButtonElement | null;
  const walletStatusEl = document.getElementById("wallet-connect-status");
  const walletBadgeEl = document.getElementById("wallet-verified-badge");
  const walletSummaryEl = document.getElementById("wallet-agent-summary");

  let selectedWallet: DiscoveredWallet | null = null;
  let connectedContext: {
    userAddress: string;
    network: string;
    agentAddress: string;
    builderWallet: string;
    builderMaxFeeRate: string;
    chainId: number;
    signatureChainIdHex: string;
    hyperliquidChain: "Mainnet" | "Testnet";
  } | null = null;

  const renderWalletProviders = (wallets: DiscoveredWallet[]): void => {
    if (!providerListEl) return;
    providerListEl.innerHTML = "";
    if (!wallets.length) {
      const empty = document.createElement("span");
      empty.className = "panel-meta";
      empty.textContent = "No EVM wallet extension detected. Install MetaMask, Rabby, or Phantom.";
      providerListEl.appendChild(empty);
      return;
    }
    if (!selectedWallet) selectedWallet = wallets[0];
    wallets.forEach((w) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "wallet-provider-btn";
      btn.setAttribute("aria-pressed", String(selectedWallet?.id === w.id));
      if (w.icon) {
        const img = document.createElement("img");
        img.src = w.icon;
        img.alt = "";
        img.className = "wallet-provider-icon";
        btn.appendChild(img);
      }
      const label = document.createElement("span");
      label.textContent = w.name;
      btn.appendChild(label);
      btn.addEventListener("click", () => {
        selectedWallet = w;
        renderWalletProviders(wallets);
      });
      providerListEl.appendChild(btn);
    });
  };
  renderWalletProviders(initEip6963Discovery(renderWalletProviders));

  if (step1Btn) {
    step1Btn.addEventListener("click", () => {
      void (async () => {
        if (!selectedWallet) {
          if (walletStatusEl) walletStatusEl.textContent = "Please install or select an EVM wallet (MetaMask, Rabby, Phantom EVM).";
          return;
        }
        const network = (document.getElementById("wallet-network-select") as HTMLSelectElement | null)?.value ?? "HYPERLIQUID_TESTNET";
        try {
          if (walletStatusEl) walletStatusEl.textContent = `Requesting account from ${selectedWallet.name}...`;
          const userAddress = await requestWalletAccount(selectedWallet.provider);
          const nonceRes = await apiFetch(`/api/v1/meridix/wallet/nonce?address=${encodeURIComponent(userAddress)}`, {}, true);
          if (!nonceRes.ok) {
            if (walletStatusEl) walletStatusEl.textContent = "Please Sign In first before connecting your wallet.";
            return;
          }
          const nonceData = (await nonceRes.json()) as { nonce_id: string; nonce_message: string };
          if (walletStatusEl) walletStatusEl.textContent = "Please sign the ownership proof (zero gas) in your wallet...";
          const signature = await signOwnershipNonce(selectedWallet.provider, userAddress, nonceData.nonce_message);
          const connRes = await apiFetch(
            "/api/v1/meridix/wallet/connect",
            {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({
                user_main_address: userAddress,
                network,
                nonce_id: nonceData.nonce_id,
                nonce_message: nonceData.nonce_message,
                signature,
              }),
            },
            true
          );
          if (!connRes.ok) {
            const err = (await connRes.json().catch(() => ({}))) as { detail?: string };
            throw new Error(err.detail || `Wallet connect failed (HTTP ${connRes.status})`);
          }
          const d = (await connRes.json()) as {
            agent_address: string;
            builder_wallet: string;
            builder_max_fee_rate: string;
            chain_id: number;
            signature_chain_id: string;
            hyperliquid_chain: "Mainnet" | "Testnet";
          };
          connectedContext = {
            userAddress,
            network,
            agentAddress: d.agent_address,
            builderWallet: d.builder_wallet,
            builderMaxFeeRate: d.builder_max_fee_rate || "0.1%",
            chainId: d.chain_id || 421614,
            signatureChainIdHex: d.signature_chain_id || "0x66eee",
            hyperliquidChain: d.hyperliquid_chain || "Testnet",
          };
          if (step2Btn) step2Btn.disabled = false;
          if (walletSummaryEl) {
            walletSummaryEl.hidden = false;
            walletSummaryEl.textContent = `Main: ${userAddress.slice(0, 6)}...${userAddress.slice(-4)} • Trade-Only Agent: ${d.agent_address.slice(0, 8)}...${d.agent_address.slice(-4)}`;
          }
          if (walletStatusEl) walletStatusEl.textContent = "Step 1 complete! Proceed to Step 2 (ApproveAgent).";
        } catch (err: unknown) {
          if (walletStatusEl) walletStatusEl.textContent = String(err instanceof Error ? err.message : err);
        }
      })();
    });
  }

  if (step2Btn) {
    step2Btn.addEventListener("click", () => {
      void (async () => {
        if (!selectedWallet || !connectedContext) return;
        try {
          if (walletStatusEl) walletStatusEl.textContent = "Sign ApproveAgent (EIP-712, zero gas) in your wallet...";
          const signed = await signHyperliquidApproveAgent({
            provider: selectedWallet.provider,
            userAddress: connectedContext.userAddress,
            agentAddress: connectedContext.agentAddress,
            hyperliquidChain: connectedContext.hyperliquidChain,
            chainId: connectedContext.chainId,
            signatureChainIdHex: connectedContext.signatureChainIdHex,
          });
          const res = await apiFetch(
            "/api/v1/meridix/wallet/broadcast-hl-action",
            {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ network: connectedContext.network, ...signed }),
            },
            true
          );
          if (!res.ok) throw new Error(`ApproveAgent broadcast failed (HTTP ${res.status})`);
          if (step3Btn) step3Btn.disabled = false;
          if (walletStatusEl) walletStatusEl.textContent = "Step 2 complete! Proceed to Step 3 (ApproveBuilderFee).";
        } catch (err: unknown) {
          if (walletStatusEl) walletStatusEl.textContent = String(err instanceof Error ? err.message : err);
        }
      })();
    });
  }

  if (step3Btn) {
    step3Btn.addEventListener("click", () => {
      void (async () => {
        if (!selectedWallet || !connectedContext) return;
        try {
          if (walletStatusEl) walletStatusEl.textContent = `Sign ApproveBuilderFee (${connectedContext.builderMaxFeeRate}, zero gas)...`;
          const signed = await signHyperliquidApproveBuilderFee({
            provider: selectedWallet.provider,
            userAddress: connectedContext.userAddress,
            builderWallet: connectedContext.builderWallet,
            maxFeeRate: connectedContext.builderMaxFeeRate,
            hyperliquidChain: connectedContext.hyperliquidChain,
            chainId: connectedContext.chainId,
            signatureChainIdHex: connectedContext.signatureChainIdHex,
          });
          await apiFetch(
            "/api/v1/meridix/wallet/broadcast-hl-action",
            {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ network: connectedContext.network, ...signed }),
            },
            true
          );
          if (walletStatusEl) walletStatusEl.textContent = "Verifying ApproveAgent & BuilderFee on Hyperliquid /info...";
          const verifyRes = await apiFetch(
            "/api/v1/meridix/wallet/verify-onchain",
            {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ network: connectedContext.network }),
            },
            true
          );
          const v = (await verifyRes.json()) as { ready_to_trade?: boolean; detail?: string };
          if (v.ready_to_trade) {
            if (walletBadgeEl) {
              walletBadgeEl.textContent = "CONNECTED & VERIFIED ON-CHAIN";
              walletBadgeEl.className = "pill pill-live tabular";
            }
            if (walletStatusEl) walletStatusEl.textContent = "CONNECTED & VERIFIED ON-CHAIN — Ready for 24/7 autonomous execution.";
            void loadMeridixPlatformOverview();
          } else if (walletStatusEl) {
            walletStatusEl.textContent = v.detail || "Pending on-chain confirmation — click Step 3 again in a few seconds.";
          }
        } catch (err: unknown) {
          if (walletStatusEl) walletStatusEl.textContent = String(err instanceof Error ? err.message : err);
        }
      })();
    });
  }

  // MERIDIX Bot Config Form
  const botForm = document.getElementById("meridix-bot-form") as HTMLFormElement | null;
  if (botForm) {
    botForm.addEventListener("submit", (ev) => {
      ev.preventDefault();
      const strategy_mode = (document.getElementById("bot-strategy-select") as HTMLSelectElement | null)?.value ?? "V21_DUAL_MODE_2027";
      const rawRisk = Number.parseFloat((document.getElementById("bot-risk-input") as HTMLInputElement | null)?.value || "1.0");
      const risk_per_trade_pct = Math.min(Math.max(Number.isFinite(rawRisk) ? rawRisk : 1.0, 0.25), 2.0);
      const max_leverage = Math.min(Math.max(Number.parseInt((document.getElementById("bot-lev-input") as HTMLInputElement | null)?.value || "5", 10), 1), 10);
      const bot_enabled = Boolean((document.getElementById("bot-enabled-toggle") as HTMLInputElement | null)?.checked);
      const statusEl = document.getElementById("bot-save-status");
      if (rawRisk > 2.0 && statusEl) {
        statusEl.textContent = "Risk capped safely at 2.0% maximum per trade (real-money protection).";
      }
      void (async () => {
        const res = await apiFetch(
          "/api/v1/meridix/bot/config",
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ bot_enabled, strategy_mode, risk_per_trade_pct, max_leverage }),
          },
          true
        );
        if (statusEl) {
          statusEl.textContent = res.ok ? `SAVED: ${strategy_mode} • Risk ${risk_per_trade_pct}% • Lev ${max_leverage}x • ${bot_enabled ? "ENABLED" : "PAUSED"}` : "Sign In / Pro subscription required to save bot config.";
        }
        void loadMeridixPlatformOverview();
      })();
    });
  }

  // SUPER_ADMIN Global Emergency Kill-Switch Buttons
  const haltBtn = document.getElementById("admin-halt-btn");
  const resumeBtn = document.getElementById("admin-resume-btn");
  const toggleKillSwitch = (active: boolean): void => {
    void (async () => {
      const res = await apiFetch(
        "/api/v1/meridix/admin/kill-switch",
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ active, actor_role: "SUPER_ADMIN" }),
        },
        true
      );
      const st = document.getElementById("admin-ks-status");
      if (st && res.ok) {
        st.textContent = active ? "GLOBAL EMERGENCY KILL-SWITCH ACTIVATED — All fan-out bots halted." : "All MERIDIX bots resumed.";
      }
      void loadMeridixPlatformOverview();
    })();
  };
  if (haltBtn) haltBtn.addEventListener("click", () => toggleKillSwitch(true));
  if (resumeBtn) resumeBtn.addEventListener("click", () => toggleKillSwitch(false));

  // Trade Ledger Filter buttons
  const filterBtns = Array.from(document.querySelectorAll<HTMLButtonElement>(".ledger-filter-btn"));
  filterBtns.forEach((btn) => {
    btn.addEventListener("click", () => {
      const f = (btn.dataset.filter ?? "ALL") as AppState["ledgerFilter"];
      state.ledgerFilter = f;
      filterBtns.forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.filter === f)));
      renderBacktestLab();
    });
  });

  // Populate 24/7 Ops panel
  void (async () => {
    try {
      const [hRes, aRes] = await Promise.all([
        fetch(`${apiBase()}/api/v1/health`),
        fetch(`${apiBase()}/api/v1/autopilot/status`),
      ]);
      const health = hRes.ok ? ((await hRes.json()) as Record<string, unknown>) : {};
      const auto = aRes.ok ? ((await aRes.json()) as Record<string, unknown>) : {};
      const pill = document.getElementById("ops-mode-pill");
      const grid = document.getElementById("ops-status-grid");
      if (pill) {
        pill.textContent = String(health.execution_mode ?? "PAPER_MODE").toUpperCase();
        pill.className = "pill pill-live tabular";
      }
      if (grid) {
        grid.replaceChildren();
        const st = (auto.status ?? {}) as Record<string, unknown>;
        const rows: Array<[string, string]> = [
          ["Execution Engine", String(health.execution_mode ?? "SIGNAL_FIRST / PAPER")],
          ["DB / Bus Backend", `${String(health.db_backend ?? "sqlite")} / ${String(health.bus_backend ?? "memory")}`],
          ["Autopilot Heartbeat", auto.running ? `ACTIVE (${String(st.uptime_min ?? 0)}m)` : "STANDBY"],
          ["Circuit Breakers", "Daily -2% • Weekly -5% • Monthly -10%"],
          ["HWM De-Risking", "Auto 0.5% Risk when DD > 4%"],
          ["Real-Money Lock", "Requires EXECUTION_MODE=LIVE & CONFIRMED=YES"],
        ];
        for (const [k, v] of rows) {
          const box = document.createElement("div");
          box.className = "kv-item";
          const lbl = document.createElement("span");
          lbl.className = "kv-label";
          lbl.textContent = k;
          const val = document.createElement("span");
          val.className = "kv-val tabular";
          val.textContent = v;
          box.append(lbl, val);
          grid.appendChild(box);
        }
      }
    } catch {
      // Ignore transient ops poll errors
    }
  })();

  const resetZoomBtn = document.getElementById("tv-reset-zoom-btn");
  if (resetZoomBtn) {
    resetZoomBtn.addEventListener("click", () => {
      resetTradingViewZoom();
    });
  }

  // TradingView Auto-Draw, Drawing Toolbar, and Indicator Toggles
  const autoDrawBtn = document.getElementById("tv-autodraw-btn");
  if (autoDrawBtn) {
    autoDrawBtn.addEventListener("click", () => {
      const next = autoDrawBtn.getAttribute("aria-pressed") !== "true";
      autoDrawBtn.setAttribute("aria-pressed", String(next));
      autoDrawBtn.classList.toggle("btn-active", next);
      autoDrawBtn.textContent = next ? "Auto-Draw: ON" : "Auto-Draw: OFF";
      setTradingViewAutoDraw(next);
    });
  }

  const toolBtns = Array.from(document.querySelectorAll<HTMLButtonElement>(".tv-tool-btn"));
  toolBtns.forEach((btn) => {
    btn.addEventListener("click", () => {
      const mode = (btn.dataset.tool ?? "cursor") as DrawingToolMode;
      setTradingViewTool(mode);
      toolBtns.forEach((b) => {
        const active = b === btn;
        b.setAttribute("aria-pressed", String(active));
        b.classList.toggle("btn-active", active);
      });
    });
  });

  const clearDrawBtn = document.getElementById("tv-clear-drawings-btn");
  if (clearDrawBtn) {
    clearDrawBtn.addEventListener("click", () => clearTradingViewDrawings());
  }

  const indBtns = Array.from(document.querySelectorAll<HTMLButtonElement>(".tv-ind-btn"));
  indBtns.forEach((btn) => {
    btn.addEventListener("click", () => {
      const key = btn.dataset.ind as "ema50" | "ema200" | "vwap" | "bb" | "vp" | undefined;
      if (!key) return;
      const next = btn.getAttribute("aria-pressed") !== "true";
      btn.setAttribute("aria-pressed", String(next));
      btn.classList.toggle("btn-active", next);
      toggleTradingViewIndicator(key, next);
    });
  });

  // AXIOM-Style PnL Calendar Modal bindings
  let calYear = 2026;
  let calMonth = 11;
  const calModal = document.getElementById("pnl-calendar-modal");
  const formatCompactIdr = (v: number): string => {
    const sign = v >= 0 ? "+" : "-";
    const abs = Math.abs(v);
    if (abs >= 1_000_000) return `${sign}Rp${(abs / 1_000_000).toFixed(2)}M`;
    if (abs >= 1_000) return `${sign}Rp${(abs / 1_000).toFixed(0)}K`;
    return `${sign}Rp${abs.toFixed(0)}`;
  };
  const loadPnlCalendar = async (): Promise<void> => {
    try {
      const res = await fetch(`${apiBase()}/api/v1/meridix/pnl-calendar?year=${calYear}&month=${calMonth}`);
      if (!res.ok) return;
      const d = (await res.json()) as {
        month_name: string;
        year: number;
        first_weekday: number;
        net_pnl_idr: number;
        pos_days: number;
        pos_sum_idr: number;
        neg_days: number;
        neg_sum_idr: number;
        best_day: number;
        current_streak: number;
        best_streak: number;
        days: Array<{ day: number; pnl_idr: number; trades: number }>;
      };
      const lbl = document.getElementById("cal-month-label");
      const net = document.getElementById("cal-net-pnl");
      const wBar = document.getElementById("cal-ratio-win");
      const lBar = document.getElementById("cal-ratio-loss");
      const wMeta = document.getElementById("cal-win-meta");
      const lMeta = document.getElementById("cal-loss-meta");
      const streak = document.getElementById("cal-streak-meta");
      const grid = document.getElementById("cal-days-grid");

      if (lbl) lbl.textContent = `${d.month_name.slice(0, 3)} ${d.year}`;
      if (net) {
        net.textContent = formatCompactIdr(d.net_pnl_idr);
        net.style.color = d.net_pnl_idr >= 0 ? "var(--signal-buy)" : "var(--signal-sell)";
      }
      const totDays = Math.max(d.pos_days + d.neg_days, 1);
      if (wBar) wBar.style.width = `${(d.pos_days / totDays) * 100}%`;
      if (lBar) lBar.style.width = `${(d.neg_days / totDays) * 100}%`;
      if (wMeta) wMeta.textContent = `${d.pos_days} win days / ${formatCompactIdr(d.pos_sum_idr)}`;
      if (lMeta) lMeta.textContent = `${d.neg_days} loss days / ${formatCompactIdr(d.neg_sum_idr)}`;
      if (streak) streak.textContent = `Current Positive Streak: ${d.current_streak} days • Best Positive Streak: ${d.best_streak} days`;

      if (grid) {
        grid.replaceChildren();
        for (let b = 0; b < d.first_weekday; b++) {
          const emp = document.createElement("div");
          emp.className = "cal-day-cell cal-day-empty";
          grid.appendChild(emp);
        }
        for (const item of d.days) {
          const cell = document.createElement("div");
          const cls =
            item.day === d.best_day && item.pnl_idr > 0
              ? "cal-day-best"
              : item.pnl_idr > 0
                ? "cal-day-win"
                : item.pnl_idr < 0
                  ? "cal-day-loss"
                  : "";
          cell.className = `cal-day-cell ${cls}`;
          const num = document.createElement("span");
          num.className = "cal-day-num";
          num.textContent = String(item.day);
          const val = document.createElement("span");
          val.className = "cal-day-val";
          val.textContent = item.trades > 0 ? formatCompactIdr(item.pnl_idr) : "—";
          if (item.pnl_idr > 0) val.style.color = item.day === d.best_day ? "var(--accent-gold)" : "var(--signal-buy)";
          else if (item.pnl_idr < 0) val.style.color = "var(--signal-sell)";
          cell.append(num, val);
          grid.appendChild(cell);
        }
      }
    } catch {
      // Keep modal responsive on error
    }
  };
  document.getElementById("open-calendar-btn")?.addEventListener("click", () => {
    if (calModal) calModal.hidden = false;
    void loadPnlCalendar();
  });
  document.getElementById("cal-close-btn")?.addEventListener("click", () => {
    if (calModal) calModal.hidden = true;
  });
  document.getElementById("cal-prev-btn")?.addEventListener("click", () => {
    calMonth -= 1;
    if (calMonth < 1) {
      calMonth = 12;
      calYear -= 1;
    }
    void loadPnlCalendar();
  });
  document.getElementById("cal-next-btn")?.addEventListener("click", () => {
    calMonth += 1;
    if (calMonth > 12) {
      calMonth = 1;
      calYear += 1;
    }
    void loadPnlCalendar();
  });

  // --- Sprint 2: Chart Fullscreen Mode (⛶ / F / Esc + ResizeObserver) ---
  const chartStage = document.getElementById("chart-stage-container");
  const tvContainer = document.getElementById("tv-chart-container");
  const fsBtn = document.getElementById("tv-fullscreen-btn");
  const toggleChartFullscreen = async (): Promise<void> => {
    if (!chartStage) return;
    try {
      if (document.fullscreenElement === chartStage) {
        await document.exitFullscreen();
      } else {
        await chartStage.requestFullscreen();
      }
    } catch {
      // Ignore fullscreen denial
    }
  };
  fsBtn?.addEventListener("click", () => {
    void toggleChartFullscreen();
  });
  document.addEventListener("fullscreenchange", () => {
    const isFs = document.fullscreenElement === chartStage;
    if (fsBtn) fsBtn.textContent = isFs ? "✕ Exit Fullscreen" : "⛶ Fullscreen";
    if (tvContainer) {
      const r = tvContainer.getBoundingClientRect();
      resizeTradingViewChart(r.width, r.height);
    }
  });
  document.addEventListener("keydown", (ev) => {
    const tag = (ev.target as HTMLElement | null)?.tagName ?? "";
    if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
    if ((ev.key === "f" || ev.key === "F") && !ev.ctrlKey && !ev.metaKey && !ev.altKey) {
      if (state.activeView === "live") {
        ev.preventDefault();
        void toggleChartFullscreen();
      }
    }
  });
  if (tvContainer && typeof ResizeObserver !== "undefined") {
    const ro = new ResizeObserver((entries) => {
      for (const entry of entries) {
        const cr = entry.contentRect;
        if (cr.width > 100 && cr.height > 100) {
          resizeTradingViewChart(cr.width, cr.height);
        }
      }
    });
    ro.observe(tvContainer);
  }

  // --- Sprint 3: 1-Month Causal Market Replay & Browser Video Recorder ---
  const replayHud = document.getElementById("replay-hud-bar");
  const replayMonthInput = document.getElementById("replay-month-input") as HTMLInputElement | null;
  const replayTfSelect = document.getElementById("replay-tf-select") as HTMLSelectElement | null;
  const replaySpeedSelect = document.getElementById("replay-speed-select") as HTMLSelectElement | null;
  const replayFormatSelect = document.getElementById("replay-format-select") as HTMLSelectElement | null;
  const replayScrubber = document.getElementById("replay-scrubber") as HTMLInputElement | null;
  const replayProgressLabel = document.getElementById("replay-progress-label");
  const replayLiveStats = document.getElementById("replay-live-stats");
  const replayStatusText = document.getElementById("replay-status-text");
  const replayPlayBtn = document.getElementById("replay-play-btn");
  const replayRecordBtn = document.getElementById("replay-record-btn");

  const replayRecorder = new CausalReplayRecorder({
    onStatus: (text) => {
      if (replayStatusText) replayStatusText.textContent = text;
    },
    onProgress: (cur, total, entry) => {
      if (replayScrubber) {
        replayScrubber.max = String(Math.max(1, total - 1));
        replayScrubber.value = String(Math.max(0, cur - 1));
      }
      if (replayProgressLabel) replayProgressLabel.textContent = `Candle ${cur} / ${total}`;
      if (replayLiveStats && entry?.stats_snapshot) {
        const st = entry.stats_snapshot;
        const sg = st.return_pct >= 0 ? "+" : "";
        replayLiveStats.textContent = `$${st.equity_usd.toFixed(2)} (${sg}${st.return_pct.toFixed(1)}%) • T:${st.trades} • WR ${st.win_rate.toFixed(1)}%`;
      }
    },
    onRecordingChange: (recording) => {
      if (replayRecordBtn) {
        replayRecordBtn.textContent = recording ? "⏹ Stop & Save" : "⏺ Record & Save";
        replayRecordBtn.classList.toggle("is-recording", recording);
      }
    },
    onExitReplay: () => {
      void loadAssetSpecificViews(state.selectedAsset);
    },
  });

  const loadReplayMonth = async (autoRecord = false): Promise<void> => {
    const ym = (replayMonthInput?.value || "2026-11").split("-");
    const year = Number(ym[0]) || 2026;
    const month = Number(ym[1]) || 11;
    const tf = replayTfSelect?.value || "1H";
    const sym = state.selectedAsset.replace("/", "");
    if (replayStatusText) replayStatusText.textContent = `Loading ${sym} ${tf} ${year}-${String(month).padStart(2, "0")}...`;
    try {
      const qs = new URLSearchParams({ symbol: sym, timeframe: tf, year: String(year), month: String(month) });
      const res = await apiFetch(`${apiBase()}/api/v1/replay/month?${qs.toString()}`);
      if (!res.ok) {
        if (replayStatusText) replayStatusText.textContent = `Replay error HTTP ${res.status} (login required)`;
        return;
      }
      const payload = (await res.json()) as ReplayMonthPayload;
      replayRecorder.setSpeed(Number(replaySpeedSelect?.value || 15));
      replayRecorder.setFormat((replayFormatSelect?.value || "16:9") as VideoFormat);
      replayRecorder.loadPayload(payload);
      if (autoRecord) {
        replayRecorder.startRecording();
        if (replayPlayBtn) replayPlayBtn.textContent = "⏸ Pause";
      }
    } catch {
      if (replayStatusText) replayStatusText.textContent = "Gagal memuat data replay.";
    }
  };

  document.getElementById("tv-replay-toggle-btn")?.addEventListener("click", () => {
    if (!replayHud) return;
    replayHud.hidden = !replayHud.hidden;
    if (!replayHud.hidden && !replayRecorder.isLoaded()) {
      void loadReplayMonth(false);
    }
  });
  document.getElementById("replay-load-btn")?.addEventListener("click", () => {
    void loadReplayMonth(false);
  });
  replaySpeedSelect?.addEventListener("change", () => {
    replayRecorder.setSpeed(Number(replaySpeedSelect.value || 15));
  });
  replayFormatSelect?.addEventListener("change", () => {
    replayRecorder.setFormat((replayFormatSelect.value || "16:9") as VideoFormat);
  });
  replayPlayBtn?.addEventListener("click", () => {
    if (!replayRecorder.isLoaded()) {
      void loadReplayMonth(false);
      return;
    }
    if (replayRecorder.isPlaying()) {
      replayRecorder.pause();
      replayPlayBtn.textContent = "▶ Play";
    } else {
      replayRecorder.play();
      replayPlayBtn.textContent = "⏸ Pause";
    }
  });
  document.getElementById("replay-step-back-btn")?.addEventListener("click", () => {
    replayRecorder.step(-1);
    if (replayPlayBtn) replayPlayBtn.textContent = "▶ Play";
  });
  document.getElementById("replay-step-fwd-btn")?.addEventListener("click", () => {
    replayRecorder.step(1);
    if (replayPlayBtn) replayPlayBtn.textContent = "▶ Play";
  });
  replayScrubber?.addEventListener("input", () => {
    replayRecorder.pause();
    if (replayPlayBtn) replayPlayBtn.textContent = "▶ Play";
    replayRecorder.resetToIndex(Number(replayScrubber.value || 0));
  });
  replayRecordBtn?.addEventListener("click", () => {
    if (replayRecorder.getRecording()) {
      replayRecorder.stopRecordingAndSave();
      replayRecorder.pause();
      if (replayPlayBtn) replayPlayBtn.textContent = "▶ Play";
    } else if (!replayRecorder.isLoaded()) {
      void loadReplayMonth(true);
    } else {
      replayRecorder.startRecording();
      if (replayPlayBtn) replayPlayBtn.textContent = "⏸ Pause";
    }
  });
  document.getElementById("replay-close-btn")?.addEventListener("click", () => {
    replayRecorder.stop();
    if (replayHud) replayHud.hidden = true;
    if (replayPlayBtn) replayPlayBtn.textContent = "▶ Play";
    void loadAssetSpecificViews(state.selectedAsset);
  });
  document.getElementById("cal-record-replay-btn")?.addEventListener("click", () => {
    if (calModal) calModal.hidden = true;
    if (replayMonthInput) {
      replayMonthInput.value = `${calYear}-${String(calMonth).padStart(2, "0")}`;
    }
    if (replayTfSelect) replayTfSelect.value = "1H";
    if (replayHud) replayHud.hidden = false;
    void loadReplayMonth(true);
  });

  window.addEventListener("resize", () => {
    const sig = state.signals[state.selectedAsset];
    if (sig) {
      renderLiveChart(sig);
    }
    renderBacktestLab();
  });
}

document.addEventListener("DOMContentLoaded", () => {
  bindEvents();
  // Immediately hydrate Crypsell MERIDIX cards & Your Assets glow curve without waiting on slow signals
  renderMeridixDashboardCards();
  void loadMeridixPlatformOverview();
  void loadKnowledgeArchive();
  void loadAnalysisHistory();
  // Hydrate both XAU/USD and BTC/USDT live prices immediately for Single Source of Truth (BUG-02)
  const primeBothAssetPrices = async (): Promise<void> => {
    await Promise.all(
      (["XAU/USD", "BTC/USDT"] as const).map(async (sym) => {
        try {
          const r = await apiFetch(`/api/v1/chart/history?asset=${encodeURIComponent(sym)}&timeframe=1H&limit=50`);
          if (!r.ok) return;
          const d = (await r.json()) as { latest_price?: number; bars?: Array<{ close: number }> };
          if (Array.isArray(d.bars) && d.bars.length > 0) {
            marketPriceCache[sym] = d.bars[d.bars.length - 1].close;
          } else if (typeof d.latest_price === "number" && d.latest_price > 0) {
            marketPriceCache[sym] = d.latest_price;
          }
        } catch {
          // Non-fatal
        }
      }),
    );
    renderMeridixDashboardCards();
  };
  void primeBothAssetPrices();

  void loadInitialDashboard().then(() => {
    void fetchRealHistoricalBars();
    connectWebSocket();
    void runMultiYearBacktestLab();
    window.setInterval(() => {
      void fetchRealHistoricalBars();
      void primeBothAssetPrices();
    }, 20_000);
  });
});

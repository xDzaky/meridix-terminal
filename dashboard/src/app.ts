import { renderCandlestickChart } from "./chart.ts";
import type {
  AssetSymbol,
  BacktestSummary,
  ChartOverlayBar,
  CompositeSignal,
  MacroCalendarEvent,
  MacroOnChainContext,
  ScoredNewsItem,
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
}

const FACTOR_WEIGHTS: Record<AssetSymbol, Record<string, number>> = {
  "XAU/USD": {
    trend_score: 0.25,
    fundamental_score: 0.25,
    orderflow_score: 0.18,
    momentum_score: 0.12,
    kronos_score: 0.10,
    news_score: 0.10,
  },
  "BTC/USDT": {
    trend_score: 0.22,
    fundamental_score: 0.23,
    orderflow_score: 0.23,
    momentum_score: 0.12,
    kronos_score: 0.12,
    news_score: 0.08,
  },
};

const FACTOR_LABELS: Record<string, string> = {
  trend_score: "HTF EMA + SuperTrend",
  fundamental_score: "Macro / COT / On-Chain",
  orderflow_score: "VWAP-VP / CVD-OI-FR",
  momentum_score: "RSI + MACD + Squeeze",
  kronos_score: "Kronos K-Line (12B)",
  news_score: "FinBERT News (6h Decay)",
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
};

function apiBase(): string {
  const custom = (window as unknown as { __API_BASE__?: string }).__API_BASE__;
  return custom ?? "";
}

function formatPrice(val: number, asset: AssetSymbol): string {
  return val.toLocaleString("en-US", {
    minimumFractionDigits: 2,
    maximumFractionDigits: asset === "XAU/USD" ? 2 : 2,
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

let isEvaluating = false;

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
  const el = document.getElementById("ws-status-pill");
  if (!el) return;
  el.textContent = state.wsConnected ? "WS STREAM LIVE" : "REST POLLING READY";
  el.className = state.wsConnected ? "pill pill-live tabular" : "pill tabular";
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
  setKv("kv-timeframe", sig.timeframe);
  setKv(
    "kv-updated",
    sig.timestamp_utc.slice(11, 19) + " UTC",
  );

  // 6-Factor Confluence Bars
  const container = document.getElementById("factor-bars-container");
  if (container) {
    container.replaceChildren();
    const weights = FACTOR_WEIGHTS[sig.asset];
    const entries = Object.entries(sig.factors) as Array<[keyof typeof sig.factors, number]>;
    for (const [key, val] of entries) {
      const row = document.createElement("div");
      row.className = "factor-row";

      const label = document.createElement("span");
      const wPct = Math.round((weights[key] ?? 0.15) * 100);
      label.textContent = `${FACTOR_LABELS[key]} (${wPct}%)`;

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
      num.className = "tabular";
      num.style.textAlign = "right";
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
      ["Entry Level", `$${formatPrice(rp.entry_price, sig.asset)}`],
      ["Stop-Loss (ATR)", `$${formatPrice(rp.stop_loss, sig.asset)}`],
      ["TP1 (40% -> BE)", `$${formatPrice(rp.take_profit_1, sig.asset)}`],
      ["TP2 (40% Target)", `$${formatPrice(rp.take_profit_2, sig.asset)}`],
      ["TP3 (20% Runner)", rp.trailing_stop_rule],
      ["Blended R:R", `1 : ${rp.risk_reward_ratio.toFixed(2)}`],
      ["Effective Risk %", `${rp.suggested_risk_pct.toFixed(2)}%`],
      ["Position Size", `${rp.suggested_position_qty.toFixed(4)} units`],
    );
  } else {
    const lastClose = state.bars.length > 0 ? state.bars[state.bars.length - 1].close : 0;
    items.push(
      ["Execution Status", sig.blackout_active ? "BLOCKED (BLACKOUT)" : "STANDBY (NEUTRAL)"],
      ["Reference Price", lastClose > 0 ? `$${formatPrice(lastClose, sig.asset)}` : "—"],
      ["Stop-Loss", "Awaiting >= |35| Confluence"],
      ["Position Size", "0.0000 units"],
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
      "Multi-agent synthesis stands by while |S_total| < 35 and volatility regime remains within normal bounds.";
    metaEl.textContent = "Gate: Standby (0.0 adj)";
    return;
  }

  if (debateBox) debateBox.hidden = false;

  const syn = sig.agent_synthesis;
  regimeEl.textContent = syn.macro_regime_summary;
  metaEl.textContent = `Adj: ${formatSigned(syn.confidence_adjustment, 1)} pts | Invalidation: $${formatPrice(syn.key_invalidation_level, sig.asset)}`;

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
    ["CFTC Gold 52w Pct", `${(c.cftc_gold_percentile_52w * 100).toFixed(0)}% (${c.cftc_gold_net_long.toLocaleString()} net)`],
    ["US Net Liquidity", `$${c.us_net_liquidity_bn.toLocaleString()}B (${formatSigned(c.us_net_liquidity_roc_28d, 2)}%)`],
    ["Spot BTC ETF (5d)", `$${c.btc_etf_5d_netflow_musd.toFixed(0)}M (z=${formatSigned(c.btc_etf_zscore, 2)})`],
    ["BTC MVRV Z-Score", c.btc_mvrv_zscore.toFixed(2)],
    ["BTC Exch Netflow (7d)", `${c.btc_exchange_netflow_7d_btc.toLocaleString()} BTC`],
    ["Portfolio 95% CVaR", `${(c.portfolio_cvar_95 * 100).toFixed(2)}% daily`],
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
      p.textContent = item.headline;

      li.append(top, p);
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
    const cells = [
      bt.asset,
      `${bt.sharpe_ratio.toFixed(2)}`,
      `${bt.sortino_ratio.toFixed(2)}`,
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

function renderAll(): void {
  renderConnectionBadge();
  renderTabs();
  const sig = state.signals[state.selectedAsset];
  if (sig) {
    renderSignalVerdict(sig);
    renderRiskPanel(sig);
    renderAgentSynthesis(sig);
    const canvas = document.getElementById("kline-canvas") as HTMLCanvasElement | null;
    if (canvas) {
      renderCandlestickChart(canvas, state.bars, sig.risk_plan);
    }
  }
  renderMacroContext();
  renderNewsAndCalendar();
  renderBacktestTable();
}

function bindEvents(): void {
  const tabs = Array.from(document.querySelectorAll<HTMLButtonElement>(".asset-tab"));
  tabs.forEach((btn, index) => {
    btn.addEventListener("click", () => {
      const asset = btn.dataset.asset as AssetSymbol | undefined;
      if (asset && asset !== state.selectedAsset) {
        state.selectedAsset = asset;
        void loadAssetSpecificViews();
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

  window.addEventListener("resize", () => {
    const sig = state.signals[state.selectedAsset];
    const canvas = document.getElementById("kline-canvas") as HTMLCanvasElement | null;
    if (canvas && sig) {
      renderCandlestickChart(canvas, state.bars, sig.risk_plan);
    }
  });
}

document.addEventListener("DOMContentLoaded", () => {
  bindEvents();
  void loadInitialDashboard().then(() => {
    connectWebSocket();
  });
});

// MERIDIX Institutional Terminal — Core Controller, Chart Engine, Drawings & Blotter (`terminal_app.ts`)

import {
  escHtml,
  fmtPct,
  fmtPx,
  fmtUsdCompact,
  prepCanvas,
  readThemeTokens,
  renderAgentModule,
  renderAlphaModule,
  renderCapModule,
  renderDerivModule,
  renderFlowModule,
  renderFundModule,
  renderLabModule,
  renderLiqModule,
  renderMemModule,
  renderMktModule,
  renderOptModule,
  renderOracleModule,
  renderRadarModule,
  renderRegimeModule,
  renderRiskModule,
  renderWhaleModule,
  renderXvenModule,
} from "./terminal_views.ts";

interface CandleBar {
  time: number;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
}

interface ChartDrawing {
  kind: string;
  t1: number;
  p1: number;
  t2: number;
  p2: number;
}

interface LwcSeries {
  setData: (rows: Record<string, unknown>[]) => void;
  priceToCoordinate: (price: number) => number | null;
  coordinateToPrice: (y: number) => number | null;
}

interface LwcChart {
  remove: () => void;
  applyOptions: (opts: Record<string, unknown>) => void;
  resize: (w: number, h: number) => void;
  priceScale: (id: string) => { applyOptions: (opts: Record<string, unknown>) => void };
  timeScale: () => {
    fitContent: () => void;
    timeToCoordinate: (t: number) => number | null;
    coordinateToTime: (x: number) => number | null;
    subscribeVisibleLogicalRangeChange: (cb: () => void) => void;
  };
  subscribeCrosshairMove: (cb: (param: Record<string, unknown>) => void) => void;
  addSeries: (seriesCtor: unknown, opts: Record<string, unknown>) => LwcSeries;
}

interface LwcGlobal {
  createChart: (el: HTMLElement, opts: Record<string, unknown>) => LwcChart;
  CandlestickSeries: unknown;
  BarSeries: unknown;
  LineSeries: unknown;
  AreaSeries: unknown;
  HistogramSeries: unknown;
}

const MODULE_META: { code: string; label: string }[] = [
  { code: "CHART", label: "Multi-Timeframe Chart, Gann/Fib, SMC & Oscillators" },
  { code: "MKT", label: "Multi-Asset Normalized % Comparison & Heatmap" },
  { code: "LIQ", label: "L2 Order-Book Heatmap (Bookmap) & Liquidations" },
  { code: "FLOW", label: "Footprint Clusters, Volume Profile & CVD Tape" },
  { code: "DERIV", label: "Perpetuals Positioning, Basis & Funding Matrix" },
  { code: "OPT", label: "Options Chain, Black-76 Greeks & Vol Surface" },
  { code: "XVEN", label: "Cross-Exchange Quotes, Execution Cost & Venue Health" },
  { code: "CAP", label: "Sector Rotation, DeFiLlama TVL & Stablecoin Flows" },
  { code: "WHALE", label: "Observed Large Clearinghouse Fills" },
  { code: "RADAR", label: "Sanitized Multi-Source News & Catalyst Clusters" },
  { code: "MEM", label: "Point-in-Time Historical Pattern Similarity" },
  { code: "REGIME", label: "Causal Hysteresis Market Regime Classifier" },
  { code: "FUND", label: "Tokenomics Dossier & UTC Catalyst Schedule" },
  { code: "LAB", label: "Autonomous Quantitative Research Lab" },
  { code: "ORACLE", label: "Calibrated Quantile Forecast Distribution Fan" },
  { code: "ALPHA", label: "Ranked Opportunity Scanner (0-100)" },
  { code: "AGENT", label: "9-Agent Specialized Command Center" },
  { code: "RISK", label: "Independent Pre-Trade Risk Gate & Audit Log" },
];

const IND_STORAGE_KEY = "meridix_tv_indicators_v25";

interface IndicatorFlags {
  amt: boolean;
  smc: boolean;
  trend: boolean;
  trades: boolean;
  osc: boolean;
}

function loadIndicatorFlags(): IndicatorFlags {
  try {
    const raw = localStorage.getItem(IND_STORAGE_KEY);
    if (raw) {
      const p = JSON.parse(raw) as Partial<IndicatorFlags>;
      return {
        amt: p.amt !== false,
        smc: p.smc !== false,
        trend: p.trend !== false,
        trades: p.trades !== false,
        osc: p.osc !== false,
      };
    }
  } catch {
    // Ignore storage access errors
  }
  return { amt: true, smc: true, trend: true, trades: true, osc: true };
}

function saveIndicatorFlags(flags: IndicatorFlags): void {
  try {
    localStorage.setItem(IND_STORAGE_KEY, JSON.stringify(flags));
  } catch {
    // Ignore quota errors
  }
}

const state = {
  symbol: "BTC",
  timeframe: "1H",
  chartType: "candle",
  scaleMode: "linear",
  drawTool: "cursor",
  indicators: loadIndicatorFlags(),
  activeModule: "CHART",
  activeBlotter: "positions",
  wlSortKey: "vol",
  wlFilter: "",
  killSwitchActive: false,
  autopilotEnabled: true,
  watchlist: [] as Record<string, unknown>[],
  bars: [] as CandleBar[],
  amtOverlays: {} as Record<string, unknown>,
  tradeMarkers: [] as Record<string, unknown>[],
  replay: {
    active: false,
    playing: false,
    timerId: 0 as number,
    allBars: [] as CandleBar[],
    trades: [] as Record<string, unknown>[],
    cursor: 0,
    speed: 5,
    selectedTradeId: "",
    summary: {} as Record<string, unknown>,
  },
  aiBrief: {} as Record<string, unknown>,
  alphaData: {} as Record<string, unknown>,
  radarData: {} as Record<string, unknown>,
  agentsData: {} as Record<string, unknown>,
  paperData: {} as Record<string, unknown>,
  memoryList: [] as Record<string, unknown>[],
  ticketPrefill: { side: "BUY", notionalUsd: 500, stopLoss: 0, takeProfit: 0, feedback: "" },
  pendingAnchor: null as { t: number; p: number } | null,
};

let lwcChart: LwcChart | null = null;
let mainSeries: LwcSeries | null = null;
let ema20SeriesRef: LwcSeries | null = null;
let ema50SeriesRef: LwcSeries | null = null;
let vwapSeriesRef: LwcSeries | null = null;
let volSeriesRef: LwcSeries | null = null;
let chartResizeObs: ResizeObserver | null = null;
let overlayRafId = 0;
let overlayCanvas: HTMLCanvasElement | null = null;
let activeRenderSeq = 0;

function scheduleOverlaySync(): void {
  renderOverlayCanvas();
  if (overlayRafId) window.cancelAnimationFrame(overlayRafId);
  overlayRafId = window.requestAnimationFrame(() => {
    renderOverlayCanvas();
    overlayRafId = window.requestAnimationFrame(() => {
      renderOverlayCanvas();
      overlayRafId = 0;
    });
  });
}

async function fetchJson(path: string, init?: RequestInit): Promise<Record<string, unknown>> {
  const res = await fetch(path, init);
  if (!res.ok) {
    throw new Error(`HTTP ${res.status}`);
  }
  return (await res.json()) as Record<string, unknown>;
}

function drawingKey(): string {
  return `meridix.drawings.${state.symbol}.${state.timeframe}`;
}

function loadDrawings(): ChartDrawing[] {
  try {
    const raw = localStorage.getItem(drawingKey());
    if (!raw) return [];
    const parsed: unknown = JSON.parse(raw);
    return Array.isArray(parsed) ? (parsed as ChartDrawing[]) : [];
  } catch {
    return [];
  }
}

function saveDrawings(list: ChartDrawing[]): void {
  try {
    localStorage.setItem(drawingKey(), JSON.stringify(list));
  } catch {
    // Ignore storage quota issues
  }
}

// ---------------------------------------------------------------------------
// World Clocks & URL State
// ---------------------------------------------------------------------------
function updateWorldClocks(): void {
  const now = new Date();
  document.querySelectorAll<HTMLElement>("#world-clock-strip .clock-time").forEach((el) => {
    const tz = el.dataset.tz || "UTC";
    try {
      el.textContent = new Intl.DateTimeFormat("en-GB", {
        timeZone: tz,
        hour: "2-digit",
        minute: "2-digit",
        second: "2-digit",
        hour12: false,
      }).format(now);
    } catch {
      el.textContent = now.toISOString().slice(11, 19);
    }
  });
}

function syncUrlState(): void {
  const url = new URL(window.location.href);
  url.searchParams.set("sym", state.symbol);
  url.searchParams.set("mod", state.activeModule);
  url.searchParams.set("tf", state.timeframe);
  window.history.replaceState({}, "", url.toString());
}

function readInitialUrlState(): void {
  const url = new URL(window.location.href);
  const sym = (url.searchParams.get("sym") || "").toUpperCase();
  const mod = (url.searchParams.get("mod") || "").toUpperCase();
  const tf = url.searchParams.get("tf") || "";
  if (sym) state.symbol = sym;
  if (MODULE_META.some((m) => m.code === mod)) state.activeModule = mod;
  if (tf) state.timeframe = tf;
}

// ---------------------------------------------------------------------------
// Real Boot Console
// ---------------------------------------------------------------------------
async function runBootConsole(): Promise<void> {
  const overlay = document.getElementById("boot-console-overlay");
  const listEl = document.getElementById("boot-checks-list");
  const badgeEl = document.getElementById("boot-overall-badge");
  const asofEl = document.getElementById("boot-asof");
  const enterBtn = document.getElementById("boot-enter-btn");

  enterBtn?.addEventListener("click", () => {
    if (overlay) overlay.hidden = true;
  });

  try {
    const data = await fetchJson("/api/v1/terminal/boot-status");
    const overall = String(data.overall_status || "DEGRADED");
    if (badgeEl) {
      badgeEl.textContent = overall;
      badgeEl.className = `term-badge ${overall === "READY" ? "badge-buy" : "badge-warn"}`;
    }
    if (asofEl) {
      asofEl.textContent = `Verified as of ${String(data.as_of || "")} • Live execution hard-locked OFF`;
    }
    const checks = Array.isArray(data.checks) ? (data.checks as Record<string, unknown>[]) : [];
    if (listEl) {
      listEl.innerHTML = checks
        .map((c) => {
          const st = String(c.status || "READY");
          const cls = st === "READY" ? "badge-buy" : st === "HALTED" ? "badge-sell" : "badge-warn";
          return `<li class="boot-check-row">
            <strong>${escHtml(c.subsystem)}</strong>
            <span class="term-badge ${cls}">${escHtml(st)}</span>
            <span class="term-muted">${escHtml(c.detail)}</span>
          </li>`;
        })
        .join("");
    }
  } catch (err) {
    if (badgeEl) {
      badgeEl.textContent = "DEGRADED";
      badgeEl.className = "term-badge badge-sell";
    }
    if (asofEl) {
      asofEl.textContent = `Boot probe error: ${String(err)}`;
    }
  }
}

// ---------------------------------------------------------------------------
// Global Market Bar & Watchlist
// ---------------------------------------------------------------------------
function renderWatchlist(): void {
  const tbody = document.getElementById("watchlist-tbody");
  if (!tbody) return;
  const q = state.wlFilter.trim().toUpperCase();
  const rows = state.watchlist
    .filter((w) => !q || String(w.symbol).includes(q) || String(w.sector).toUpperCase().includes(q))
    .slice()
    .sort((a, b) => {
      if (state.wlSortKey === "symbol") return String(a.symbol).localeCompare(String(b.symbol));
      if (state.wlSortKey === "price") return Number(b.price ?? 0) - Number(a.price ?? 0);
      if (state.wlSortKey === "change") return Number(b.change_24h_pct ?? 0) - Number(a.change_24h_pct ?? 0);
      return Number(b.volume_24h_usd ?? 0) - Number(a.volume_24h_usd ?? 0);
    });

  tbody.innerHTML = rows
    .map((w) => {
      const sym = String(w.symbol);
      const chg = Number(w.change_24h_pct ?? 0);
      const sel = sym === state.symbol ? "is-selected" : "";
      return `<tr class="wl-row ${sel}" data-wl-sym="${escHtml(sym)}">
        <td><strong>${escHtml(sym)}</strong>${w.unusual_activity ? ' <span class="pos-txt">●</span>' : ""}</td>
        <td class="num">$${fmtPx(w.price)}</td>
        <td class="num ${chg >= 0 ? "pos-txt" : "neg-txt"}">${fmtPct(chg)}</td>
        <td class="num term-muted">${fmtUsdCompact(w.volume_24h_usd)}</td>
      </tr>`;
    })
    .join("");

  tbody.querySelectorAll<HTMLElement>("[data-wl-sym]").forEach((tr) => {
    tr.addEventListener("click", () => {
      const s = tr.dataset.wlSym;
      if (s) void selectSymbol(s);
    });
  });
}

async function refreshMarketOverview(): Promise<void> {
  const data = await fetchJson("/api/v1/terminal/market-overview");
  const gb = (data.global_bar || {}) as Record<string, unknown>;
  state.watchlist = Array.isArray(data.watchlist) ? (data.watchlist as Record<string, unknown>[]) : [];
  state.killSwitchActive = Boolean(gb.kill_switch_active);

  const setTxt = (id: string, txt: string): void => {
    const el = document.getElementById(id);
    if (el) el.textContent = txt;
  };
  setTxt("gm-mcap", fmtUsdCompact(gb.tracked_market_cap_usd));
  setTxt("gm-btcd", gb.btc_dominance_tracked_pct != null ? `${Number(gb.btc_dominance_tracked_pct).toFixed(1)}%` : "—");
  setTxt("gm-vol", fmtUsdCompact(gb.tracked_volume_24h_usd));
  setTxt("gm-oi", fmtUsdCompact(gb.tracked_open_interest_usd));
  setTxt("gm-fund", fmtPct(gb.avg_funding_8h_pct, 4));
  const fngRaw = String(gb.sentiment_note || "");
  const fngShort = fngRaw.includes("at ") ? fngRaw.split("at ")[1] : gb.euphoria_score != null ? `${String(gb.euphoria_score)} (${String(gb.euphoria_regime || "")})` : "—";
  setTxt("gm-fng", fngShort);

  const feedEl = document.getElementById("gm-feed");
  if (feedEl) {
    const fq = String(gb.feed_quality || "DEGRADED");
    feedEl.textContent = `${fq} (${Number(gb.feed_lag_ms ?? 0)}ms)`;
    feedEl.className = `term-badge ${fq === "LIVE" ? "badge-buy" : "badge-warn"}`;
  }

  const ksBtn = document.getElementById("gm-killswitch-btn");
  if (ksBtn) {
    ksBtn.textContent = state.killSwitchActive ? "KILL-SWITCH: HALTED" : "KILL-SWITCH: OFF";
  }

  const majorsEl = document.getElementById("gm-major-tickers");
  if (majorsEl) {
    majorsEl.innerHTML = state.watchlist
      .filter((w) => ["BTC", "ETH", "SOL", "PAXG"].includes(String(w.symbol)))
      .map((w) => {
        const chg = Number(w.change_24h_pct ?? 0);
        return `<span><strong>${escHtml(w.symbol)}</strong> $${fmtPx(w.price)} <span class="${chg >= 0 ? "pos-txt" : "neg-txt"}">${fmtPct(chg)}</span></span>`;
      })
      .join("");
  }

  const focusRow = state.watchlist.find((w) => w.symbol === state.symbol);
  if (focusRow) {
    setTxt("ctx-symbol", String(focusRow.symbol));
    setTxt("ctx-inst-meta", `${String(focusRow.instrument_id)} • ${String(focusRow.sector)} • ${String(focusRow.quote_currency)}`);
    setTxt("ctx-price", `$${fmtPx(focusRow.price)}`);
    const chgEl = document.getElementById("ctx-chg");
    if (chgEl) {
      const chg = Number(focusRow.change_24h_pct ?? 0);
      chgEl.textContent = fmtPct(chg);
      chgEl.className = `term-badge ${chg >= 0 ? "badge-buy" : "badge-sell"}`;
    }
  }
  renderWatchlist();
}

// ---------------------------------------------------------------------------
// Chart Engine: Lightweight Charts + Causal SMC + Gann/Fib Drawings + RSI/MACD
// ---------------------------------------------------------------------------
function computeEma(vals: number[], period: number): number[] {
  if (vals.length === 0) return [];
  const k = 2 / (period + 1);
  const out = [vals[0]];
  for (let i = 1; i < vals.length; i++) {
    out.push(vals[i] * k + out[i - 1] * (1 - k));
  }
  return out;
}

function computeRsi14(closes: number[]): number[] {
  const out = new Array<number>(closes.length).fill(50);
  if (closes.length < 15) return out;
  let avgGain = 0;
  let avgLoss = 0;
  for (let i = 1; i <= 14; i++) {
    const d = closes[i] - closes[i - 1];
    if (d > 0) avgGain += d;
    else avgLoss -= d;
  }
  avgGain /= 14;
  avgLoss /= 14;
  out[14] = avgLoss === 0 ? 100 : 100 - 100 / (1 + avgGain / avgLoss);
  for (let i = 15; i < closes.length; i++) {
    const d = closes[i] - closes[i - 1];
    avgGain = (avgGain * 13 + (d > 0 ? d : 0)) / 14;
    avgLoss = (avgLoss * 13 + (d < 0 ? -d : 0)) / 14;
    out[i] = avgLoss === 0 ? 100 : 100 - 100 / (1 + avgGain / avgLoss);
  }
  return out;
}

function renderOscillatorSubpane(): void {
  const canvas = document.getElementById("oscillator-canvas") as HTMLCanvasElement | null;
  const readout = document.getElementById("subpane-readout");
  if (!canvas || state.bars.length < 5) return;
  const p = prepCanvas(canvas, 92);
  if (!p) return;
  const { ctx, w, h } = p;
  const tk = readThemeTokens();
  ctx.fillStyle = tk.bgCanvas;
  ctx.fillRect(0, 0, w, h);

  const closes = state.bars.map((b) => b.close);
  const rsi = computeRsi14(closes);
  const ema12 = computeEma(closes, 12);
  const ema26 = computeEma(closes, 26);
  const macd = closes.map((_, i) => ema12[i] - ema26[i]);
  const sig = computeEma(macd, 9);
  const hist = macd.map((m, i) => m - sig[i]);

  if (readout) {
    readout.textContent = `RSI(14): ${rsi[rsi.length - 1].toFixed(1)} | MACD Hist: ${hist[hist.length - 1].toFixed(2)}`;
  }

  const maxHist = Math.max(...hist.map((v) => Math.abs(v)), 1e-6);
  const midY = h * 0.52;
  const barW = Math.max(1, (w - 20) / state.bars.length);

  const plotW = Math.max(40, w - 42);
  const stepW = Math.max(1.2, plotW / state.bars.length);
  // Overbought 70 / Zero / Oversold 30 dashed guides + right Y-axis scale labels
  ctx.save();
  ctx.setLineDash([3, 3]);
  ctx.strokeStyle = tk.borderSubtle;
  const y70 = h - (70 / 100) * (h - 14) - 7;
  const y30 = h - (30 / 100) * (h - 14) - 7;
  ctx.beginPath();
  ctx.moveTo(8, y70);
  ctx.lineTo(plotW + 8, y70);
  ctx.moveTo(8, midY);
  ctx.lineTo(plotW + 8, midY);
  ctx.moveTo(8, y30);
  ctx.lineTo(plotW + 8, y30);
  ctx.stroke();
  ctx.setLineDash([]);
  ctx.fillStyle = tk.inkMuted;
  ctx.font = "9px monospace";
  ctx.fillText("70", plotW + 12, y70 + 3);
  ctx.fillText("0", plotW + 14, midY + 3);
  ctx.fillText("30", plotW + 12, y30 + 3);
  ctx.restore();

  // MACD Histogram (crisp green/red bars)
  hist.forEach((hv, i) => {
    const x = 8 + i * stepW;
    const bh = Math.max(1.5, (Math.abs(hv) / maxHist) * (h * 0.36));
    ctx.fillStyle = hv >= 0 ? tk.signalBuy : tk.signalSell;
    ctx.globalAlpha = 0.65;
    ctx.fillRect(x, hv >= 0 ? midY - bh : midY, Math.max(1.5, stepW - 1), bh);
  });
  ctx.globalAlpha = 1;

  // RSI(14) curve
  ctx.strokeStyle = tk.accentGold;
  ctx.lineWidth = 1.6;
  ctx.beginPath();
  rsi.forEach((rv, i) => {
    const x = 8 + i * stepW;
    const y = h - (rv / 100) * (h - 14) - 7;
    if (i === 0) ctx.moveTo(x, y);
    else ctx.lineTo(x, y);
  });
  ctx.stroke();
}

function renderOverlayCanvas(): void {
  if (!overlayCanvas || !lwcChart || !mainSeries) return;
  const box = document.getElementById("lwc-main-container");
  if (!box) return;
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  const w = box.clientWidth;
  const h = box.clientHeight;
  overlayCanvas.width = Math.floor(w * dpr);
  overlayCanvas.height = Math.floor(h * dpr);
  const ctx = overlayCanvas.getContext("2d");
  if (!ctx) return;
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, w, h);

  const tk = readThemeTokens();
  const ts = lwcChart.timeScale();

  // 0. MERIDIX AMT Overlay (Volume Profile Histogram, PD-VAH/VAL, VPOC, TPOC, LVN, Single Prints, Poor H/L)
  const amt = state.amtOverlays;
  if (state.indicators.amt && amt && Number(amt.vpoc || 0) > 0) {
    ctx.save();
    const hist = Array.isArray(amt.profile_histogram) ? (amt.profile_histogram as Record<string, unknown>[]) : [];
    const maxBarW = Math.min(92, w * 0.14);
    for (const row of hist) {
      const yHi = mainSeries.priceToCoordinate(Number(row.high));
      const yLo = mainSeries.priceToCoordinate(Number(row.low));
      if (yHi == null || yLo == null) continue;
      const bw = Math.max(2, Number(row.vol_norm || 0) * maxBarW);
      const bh = Math.max(2, Math.abs(yLo - yHi) - 1);
      ctx.fillStyle = row.is_poc ? tk.accentGold : row.in_va ? tk.accentBtc : tk.borderStrong;
      ctx.globalAlpha = row.is_poc ? 0.55 : row.in_va ? 0.24 : 0.14;
      ctx.fillRect(w - 64 - bw, Math.min(yHi, yLo), bw, bh);
    }
    ctx.globalAlpha = 1;

    // LVN & Single Print subtle bands
    const lvns = Array.isArray(amt.lvns) ? (amt.lvns as Record<string, unknown>[]) : [];
    for (const lv of lvns.slice(0, 3)) {
      const y1 = mainSeries.priceToCoordinate(Number(lv.high));
      const y2 = mainSeries.priceToCoordinate(Number(lv.low));
      if (y1 == null || y2 == null) continue;
      ctx.fillStyle = tk.emaSlow;
      ctx.globalAlpha = 0.08;
      ctx.fillRect(0, Math.min(y1, y2), w - 64, Math.max(3, Math.abs(y2 - y1)));
    }
    ctx.globalAlpha = 1;

    const drawAmtLine = (pxVal: number, label: string, col: string, dash: number[]): void => {
      if (!Number.isFinite(pxVal) || pxVal <= 0) return;
      const py = mainSeries?.priceToCoordinate(pxVal);
      if (py == null || py < 12 || py > h - 12) return;
      ctx.setLineDash(dash);
      ctx.strokeStyle = col;
      ctx.lineWidth = dash.length === 0 ? 1.5 : 1.1;
      ctx.beginPath();
      ctx.moveTo(0, py);
      ctx.lineTo(w - 64, py);
      ctx.stroke();
      ctx.setLineDash([]);
      ctx.fillStyle = col;
      ctx.font = "bold 9px monospace";
      ctx.fillText(`${label} ${fmtPx(pxVal)}`, Math.max(8, w - 196), py - 3);
    };

    drawAmtLine(Number(amt.vah || 0), "PD-VAH", tk.accentBtc, [5, 3]);
    drawAmtLine(Number(amt.val || 0), "PD-VAL", tk.emaSlow, [5, 3]);
    drawAmtLine(Number(amt.vpoc || 0), "V-POC", tk.accentGold, []);
    drawAmtLine(Number(amt.tpoc || 0), "T-POC", tk.inkSecondary, [2, 3]);
    if (Number(amt.poor_high || 0) > 0) drawAmtLine(Number(amt.poor_high), "POOR HIGH", tk.signalSell, [2, 2]);
    if (Number(amt.poor_low || 0) > 0) drawAmtLine(Number(amt.poor_low), "POOR LOW", tk.signalBuy, [2, 2]);
    ctx.restore();
  }

  // 1. Causal SMC Structure Overlay (Zero look-ahead confirmed 3-bar pivots)
  if (state.indicators.smc && state.bars.length >= 12) {
    let lastPh: { t: number; p: number } | null = null;
    let lastPl: { t: number; p: number } | null = null;
    let trend = 0;
    const events: { t1: number; t2: number; p: number; label: string; bull: boolean }[] = [];

    for (let i = 6; i < state.bars.length; i++) {
      const pivIdx = i - 3; // Strictly causal: pivot at i-3 only known after 3 right bars close!
      const bPiv = state.bars[pivIdx];
      let isHigh = true;
      let isLow = true;
      for (let k = pivIdx - 3; k <= pivIdx + 3; k++) {
        if (k === pivIdx) continue;
        if (state.bars[k].high >= bPiv.high) isHigh = false;
        if (state.bars[k].low <= bPiv.low) isLow = false;
      }
      if (isHigh) lastPh = { t: bPiv.time, p: bPiv.high };
      if (isLow) lastPl = { t: bPiv.time, p: bPiv.low };

      const cur = state.bars[i];
      if (lastPh && cur.close > lastPh.p) {
        events.push({ t1: lastPh.t, t2: cur.time, p: lastPh.p, label: trend < 0 ? "CHoCH" : "BOS", bull: true });
        trend = 1;
        lastPh = null;
      } else if (lastPl && cur.close < lastPl.p) {
        events.push({ t1: lastPl.t, t2: cur.time, p: lastPl.p, label: trend > 0 ? "CHoCH" : "BOS", bull: false });
        trend = -1;
        lastPl = null;
      }
    }

    events.slice(-10).forEach((ev) => {
      const x1 = ts.timeToCoordinate(ev.t1);
      const x2 = ts.timeToCoordinate(ev.t2);
      const y = mainSeries?.priceToCoordinate(ev.p) ?? null;
      if (x1 == null || x2 == null || y == null) return;
      ctx.save();
      ctx.setLineDash([4, 3]);
      ctx.strokeStyle = ev.bull ? tk.signalBuy : tk.signalSell;
      ctx.lineWidth = 1.25;
      ctx.beginPath();
      ctx.moveTo(x1, y);
      ctx.lineTo(x2, y);
      ctx.stroke();
      ctx.fillStyle = ev.bull ? tk.signalBuy : tk.signalSell;
      ctx.font = "bold 9px monospace";
      ctx.fillText(ev.label, (x1 + x2) / 2 - 10, y - 4);
      ctx.restore();
    });
  }

  // 2. Persistent User Drawings (H-Line, Trendline, Channel, Fib Retrace, Gann Fan, Zone Box, R:R)
  const drawings = loadDrawings();
  for (const d of drawings) {
    const x1 = ts.timeToCoordinate(d.t1) ?? 20;
    const x2 = ts.timeToCoordinate(d.t2) ?? w - 60;
    const y1 = mainSeries.priceToCoordinate(d.p1);
    const y2 = mainSeries.priceToCoordinate(d.p2);
    if (y1 == null || y2 == null) continue;

    ctx.save();
    ctx.strokeStyle = tk.accentGold;
    ctx.fillStyle = tk.accentGold;
    ctx.lineWidth = 1.4;
    ctx.font = "10px monospace";

    if (d.kind === "hline") {
      ctx.beginPath();
      ctx.moveTo(0, y1);
      ctx.lineTo(w - 58, y1);
      ctx.stroke();
      ctx.fillText(`H $${fmtPx(d.p1)}`, 12, y1 - 4);
    } else if (d.kind === "trendline") {
      ctx.beginPath();
      ctx.moveTo(x1, y1);
      ctx.lineTo(x2, y2);
      ctx.stroke();
    } else if (d.kind === "channel") {
      const offset = -28;
      ctx.beginPath();
      ctx.moveTo(x1, y1);
      ctx.lineTo(x2, y2);
      ctx.moveTo(x1, y1 + offset);
      ctx.lineTo(x2, y2 + offset);
      ctx.stroke();
    } else if (d.kind === "box" || d.kind === "rr") {
      ctx.globalAlpha = 0.18;
      ctx.fillStyle = d.kind === "rr" ? tk.signalBuy : tk.emaSlow;
      ctx.fillRect(Math.min(x1, x2), Math.min(y1, y2), Math.abs(x2 - x1), Math.abs(y2 - y1));
      ctx.globalAlpha = 1;
      ctx.strokeRect(Math.min(x1, x2), Math.min(y1, y2), Math.abs(x2 - x1), Math.abs(y2 - y1));
    } else if (d.kind === "fib") {
      const levels = [0, 0.236, 0.382, 0.5, 0.618, 0.786, 1];
      levels.forEach((lv) => {
        const py = y1 + (y2 - y1) * lv;
        const pxVal = d.p1 + (d.p2 - d.p1) * lv;
        ctx.strokeStyle = lv === 0.618 || lv === 0.5 ? tk.signalBuy : tk.emaSlow;
        ctx.beginPath();
        ctx.moveTo(Math.min(x1, x2), py);
        ctx.lineTo(w - 60, py);
        ctx.stroke();
        ctx.fillStyle = tk.inkPrimary;
        ctx.fillText(`${(lv * 100).toFixed(1)}% ($${fmtPx(pxVal)})`, Math.min(x1, x2) + 4, py - 3);
      });
    } else if (d.kind === "gann") {
      // Institutional Gann Fan rays (1/8, 1/4, 1/3, 1/2, 1/1, 2/1, 4/1)
      const dx = x2 - x1 || 40;
      const dy = y2 - y1;
      const ratios: [string, number][] = [
        ["1/8", 0.125],
        ["1/4", 0.25],
        ["1/3", 0.333],
        ["1/2", 0.5],
        ["1/1", 1.0],
        ["2/1", 2.0],
        ["4/1", 4.0],
      ];
      ratios.forEach(([lbl, mult]) => {
        const targetX = w - 55;
        const scale = (targetX - x1) / dx;
        const targetY = y1 + dy * mult * scale;
        ctx.strokeStyle = lbl === "1/1" ? tk.accentGold : tk.signalBuy;
        ctx.beginPath();
        ctx.moveTo(x1, y1);
        ctx.lineTo(targetX, targetY);
        ctx.stroke();
        ctx.fillStyle = tk.signalBuy;
        ctx.fillText(lbl, x1 + (targetX - x1) * 0.55, y1 + (targetY - y1) * 0.55 - 3);
      });
    }
    ctx.restore();
  }

  // 3. Auto-Pilot & Replay Trade Markers + Risk/Reward Zones
  const snapBarTime = (rawSec: number): number | null => {
    if (!rawSec || state.bars.length === 0) return null;
    const firstT = state.bars[0].time;
    const lastT = state.bars[state.bars.length - 1].time;
    if (rawSec > lastT + 3600) return null;
    if (rawSec < firstT) return null;
    let best = firstT;
    for (const b of state.bars) {
      if (b.time <= rawSec) best = b.time;
      else break;
    }
    return best;
  };
  const activeTrades = (state.replay.active ? state.replay.trades : state.tradeMarkers).filter(
    (tr) => String(tr.status || "").toUpperCase() !== "REJECTED"
  );
  if (state.indicators.trades && activeTrades.length > 0 && state.bars.length > 0) {
    ctx.save();
    const lastVisibleT = state.bars[state.bars.length - 1].time;
    const xLastBar = ts.timeToCoordinate(lastVisibleT);
    for (const tr of activeTrades) {
      const rawOpenT = Number(tr.opened_ts || (tr.created_at ? Math.floor(Date.parse(String(tr.created_at)) / 1000) : 0));
      const openT = state.replay.active ? rawOpenT : snapBarTime(rawOpenT);
      if (!openT || openT > lastVisibleT) continue;
      const entryPx = Number(tr.fill_price || tr.entry_price || 0);
      const slPx = Number(tr.stop_loss || 0);
      const tpPx = Number(tr.tp2_price || tr.take_profit || 0);
      const rawCloseT = Number(tr.closed_ts || 0);
      const closeT = rawCloseT > 0 ? (state.replay.active ? rawCloseT : snapBarTime(rawCloseT)) : null;
      const x1 = ts.timeToCoordinate(openT);
      const yEnt = mainSeries.priceToCoordinate(entryPx);
      if (x1 == null || yEnt == null) continue;
      const isLong = String(tr.side || "").toUpperCase() === "LONG" || String(tr.side || "").toUpperCase() === "BUY";
      const col = isLong ? tk.signalBuy : tk.signalSell;
      const stUpper = String(tr.status || "").toUpperCase();
      const isOpenPos = stUpper === "FILLED_OPEN" || stUpper === "OPEN_RETEST_BUFFER" || stUpper === "OPEN_BEP_SECURED";

      // Entry triangle marker
      ctx.fillStyle = col;
      ctx.beginPath();
      if (isLong) {
        ctx.moveTo(x1, yEnt + 4);
        ctx.lineTo(x1 - 5, yEnt + 13);
        ctx.lineTo(x1 + 5, yEnt + 13);
      } else {
        ctx.moveTo(x1, yEnt - 4);
        ctx.lineTo(x1 - 5, yEnt - 13);
        ctx.lineTo(x1 + 5, yEnt - 13);
      }
      ctx.closePath();
      ctx.fill();

      const isSelected = Boolean(state.replay.selectedTradeId && String(tr.trade_id || "") === state.replay.selectedTradeId);
      // Render SL & TP Risk/Reward box for EVERY visible trade on screen (not just trade #1!)
      const isVisible = x1 >= -80 && x1 <= w - 58;
      if (isSelected || isVisible) {
        const x2Raw = closeT && closeT > 0 ? ts.timeToCoordinate(closeT) : (isOpenPos ? xLastBar : null);
        const x2 = x2Raw != null ? Math.min(w - 64, Math.max(x1 + 28, x2Raw + (isOpenPos ? 16 : 0))) : Math.min(w - 64, x1 + 56);
        const boxW = Math.max(18, x2 - x1);
        const ySl = slPx > 0 ? mainSeries.priceToCoordinate(slPx) : null;
        const yTp = tpPx > 0 ? mainSeries.priceToCoordinate(tpPx) : null;
        if (ySl != null) {
          ctx.fillStyle = tk.signalSell;
          ctx.globalAlpha = isSelected || isOpenPos ? 0.20 : 0.13;
          ctx.fillRect(x1, Math.min(yEnt, ySl), boxW, Math.abs(ySl - yEnt));
          ctx.globalAlpha = isSelected || isOpenPos ? 0.85 : 0.45;
          ctx.strokeStyle = tk.signalSell;
          ctx.lineWidth = isSelected || isOpenPos ? 1.3 : 0.8;
          ctx.beginPath();
          ctx.moveTo(x1, ySl);
          ctx.lineTo(x1 + boxW, ySl);
          ctx.stroke();
        }
        if (yTp != null) {
          ctx.fillStyle = tk.signalBuy;
          ctx.globalAlpha = isSelected || isOpenPos ? 0.20 : 0.13;
          ctx.fillRect(x1, Math.min(yEnt, yTp), boxW, Math.abs(yTp - yEnt));
          ctx.globalAlpha = isSelected || isOpenPos ? 0.85 : 0.45;
          ctx.strokeStyle = tk.signalBuy;
          ctx.lineWidth = isSelected || isOpenPos ? 1.3 : 0.8;
          ctx.beginPath();
          ctx.moveTo(x1, yTp);
          ctx.lineTo(x1 + boxW, yTp);
          ctx.stroke();
        }
        // Entry line across box
        ctx.globalAlpha = isOpenPos ? 0.9 : 0.55;
        ctx.strokeStyle = col;
        ctx.lineWidth = 1;
        ctx.setLineDash([3, 3]);
        ctx.beginPath();
        ctx.moveTo(x1, yEnt);
        ctx.lineTo(x1 + boxW, yEnt);
        ctx.stroke();
        ctx.setLineDash([]);
        ctx.globalAlpha = 1;
        ctx.fillStyle = col;
        ctx.font = "bold 9px monospace";
        const rTxt = tr.realized_r != null
          ? ` ${Number(tr.realized_r) >= 0 ? "+" : ""}${Number(tr.realized_r).toFixed(2)}R`
          : (tr.unrealized_pnl_usd != null ? ` $${Number(tr.unrealized_pnl_usd) >= 0 ? "+" : ""}${Number(tr.unrealized_pnl_usd).toFixed(2)}` : "");
        ctx.fillText(`${isLong ? "L" : "S"}${rTxt}`, x1 - 4, isLong ? yEnt + 23 : yEnt - 16);
      }
    }
    ctx.restore();
  }
}

function buildChartInstance(): void {
  const container = document.getElementById("lwc-main-container");
  const lwcGlobal = (window as unknown as { LightweightCharts?: LwcGlobal }).LightweightCharts;
  if (!container || !lwcGlobal) return;

  if (chartResizeObs) {
    chartResizeObs.disconnect();
    chartResizeObs = null;
  }
  if (lwcChart) {
    lwcChart.remove();
    lwcChart = null;
    mainSeries = null;
    ema20SeriesRef = null;
    ema50SeriesRef = null;
    vwapSeriesRef = null;
    volSeriesRef = null;
  }
  container.innerHTML = "";

  const tk = readThemeTokens();
  const chart = lwcGlobal.createChart(container, {
    width: Math.max(320, container.clientWidth),
    height: Math.max(200, container.clientHeight),
    layout: {
      background: { color: tk.bgCanvas },
      textColor: tk.inkSecondary,
      fontFamily: "monospace",
      fontSize: 11,
    },
    grid: {
      vertLines: { color: tk.borderSubtle },
      horzLines: { color: tk.borderSubtle },
    },
    rightPriceScale: {
      borderColor: tk.borderStrong,
      mode: state.scaleMode === "log" ? 1 : 0,
    },
    timeScale: {
      borderColor: tk.borderStrong,
      timeVisible: true,
      secondsVisible: state.timeframe.endsWith("s"),
    },
  });
  lwcChart = chart;

  if (state.chartType === "candle" || state.chartType === "heikin") {
    mainSeries = chart.addSeries(lwcGlobal.CandlestickSeries, {
      upColor: tk.signalBuy,
      downColor: tk.signalSell,
      borderUpColor: tk.signalBuy,
      borderDownColor: tk.signalSell,
      wickUpColor: tk.signalBuy,
      wickDownColor: tk.signalSell,
    });
  } else if (state.chartType === "ohlc") {
    mainSeries = chart.addSeries(lwcGlobal.BarSeries, { upColor: tk.signalBuy, downColor: tk.signalSell });
  } else if (state.chartType === "area") {
    mainSeries = chart.addSeries(lwcGlobal.AreaSeries, { lineColor: tk.emaSlow, topColor: tk.bgElevated, bottomColor: tk.bgCanvas, lineWidth: 2 });
  } else {
    mainSeries = chart.addSeries(lwcGlobal.LineSeries, { color: tk.inkPrimary, lineWidth: 2 });
  }

  ema20SeriesRef = state.indicators.trend
    ? chart.addSeries(lwcGlobal.LineSeries, { color: tk.accentGold, lineWidth: 1, priceLineVisible: false, lastValueVisible: false })
    : null;
  ema50SeriesRef = state.indicators.trend
    ? chart.addSeries(lwcGlobal.LineSeries, { color: tk.emaSlow, lineWidth: 1, priceLineVisible: false, lastValueVisible: false })
    : null;
  vwapSeriesRef = state.indicators.trend
    ? chart.addSeries(lwcGlobal.LineSeries, { color: tk.accentBtc, lineWidth: 1, lineStyle: 2, priceLineVisible: false, lastValueVisible: false })
    : null;
  volSeriesRef = chart.addSeries(lwcGlobal.HistogramSeries, {
    priceFormat: { type: "volume" },
    priceScaleId: "vol",
  });
  chart.priceScale("vol").applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } });

  updateChartSeriesData(true);

  // Attach interactive drawing & SMC canvas overlay
  overlayCanvas = document.createElement("canvas");
  overlayCanvas.className = `chart-overlay-canvas ${state.drawTool !== "cursor" ? "is-drawing" : ""}`;
  container.appendChild(overlayCanvas);

  overlayCanvas.addEventListener("click", (ev) => {
    if (state.drawTool === "cursor" || !lwcChart || !mainSeries || !overlayCanvas) return;
    const rect = overlayCanvas.getBoundingClientRect();
    const x = ev.clientX - rect.left;
    const y = ev.clientY - rect.top;
    const pVal = mainSeries.coordinateToPrice(y);
    const tRaw = lwcChart.timeScale().coordinateToTime(x);
    const tVal = typeof tRaw === "number" ? tRaw : state.bars[state.bars.length - 1]?.time || Math.floor(Date.now() / 1000);
    if (pVal == null) return;

    if (state.drawTool === "hline") {
      const list = loadDrawings();
      list.push({ kind: "hline", t1: tVal, p1: pVal, t2: tVal, p2: pVal });
      saveDrawings(list);
      renderOverlayCanvas();
      return;
    }

    if (!state.pendingAnchor) {
      state.pendingAnchor = { t: tVal, p: pVal };
    } else {
      const list = loadDrawings();
      list.push({ kind: state.drawTool, t1: state.pendingAnchor.t, p1: state.pendingAnchor.p, t2: tVal, p2: pVal });
      saveDrawings(list);
      state.pendingAnchor = null;
      renderOverlayCanvas();
    }
  });

  chart.timeScale().subscribeVisibleLogicalRangeChange(() => scheduleOverlaySync());
  container.addEventListener("wheel", () => scheduleOverlaySync(), { passive: true });
  container.addEventListener(
    "pointermove",
    (ev) => {
      if (ev.buttons > 0) scheduleOverlaySync();
    },
    { passive: true }
  );
  if (typeof ResizeObserver !== "undefined") {
    chartResizeObs = new ResizeObserver(() => {
      if (!lwcChart) return;
      lwcChart.resize(Math.max(320, container.clientWidth), Math.max(200, container.clientHeight));
      scheduleOverlaySync();
    });
    chartResizeObs.observe(container);
  }
  chart.subscribeCrosshairMove((param) => {
    const leg = document.getElementById("ohlc-hover-legend");
    if (!leg) return;
    const t = Number(param.time || 0);
    const bar = state.bars.find((b) => b.time === t) || state.bars[state.bars.length - 1];
    if (bar) {
      leg.textContent = `${state.symbol} ${state.timeframe} • O ${fmtPx(bar.open)}  H ${fmtPx(bar.high)}  L ${fmtPx(bar.low)}  C ${fmtPx(bar.close)}  V ${bar.volume.toFixed(2)}`;
    }
  });

  scheduleOverlaySync();
  if (state.indicators.osc) {
    renderOscillatorSubpane();
  }
}

function updateChartSeriesData(fitAll = false): void {
  if (!mainSeries || state.bars.length === 0) return;
  const tk = readThemeTokens();
  if (state.chartType === "line" || state.chartType === "area") {
    mainSeries.setData(state.bars.map((b) => ({ time: b.time, value: b.close })));
  } else if (state.chartType === "heikin") {
    const ha: Record<string, unknown>[] = [];
    let prevO = state.bars[0].open;
    let prevC = state.bars[0].close;
    for (const b of state.bars) {
      const hc = (b.open + b.high + b.low + b.close) / 4;
      const ho = (prevO + prevC) / 2;
      ha.push({ time: b.time, open: ho, high: Math.max(b.high, ho, hc), low: Math.min(b.low, ho, hc), close: hc });
      prevO = ho;
      prevC = hc;
    }
    mainSeries.setData(ha);
  } else {
    mainSeries.setData(state.bars.map((b) => ({ time: b.time, open: b.open, high: b.high, low: b.low, close: b.close })));
  }

  if (ema20SeriesRef && ema50SeriesRef && vwapSeriesRef) {
    const closes = state.bars.map((b) => b.close);
    const e20 = computeEma(closes, 20);
    const e50 = computeEma(closes, 50);
    ema20SeriesRef.setData(state.bars.map((b, i) => ({ time: b.time, value: e20[i] })));
    ema50SeriesRef.setData(state.bars.map((b, i) => ({ time: b.time, value: e50[i] })));
    let cumPv = 0;
    let cumV = 0;
    const vwapPts = state.bars.map((b) => {
      const tp = (b.high + b.low + b.close) / 3;
      const vol = Math.max(b.volume, 1e-6);
      cumPv += tp * vol;
      cumV += vol;
      return { time: b.time, value: cumPv / cumV };
    });
    vwapSeriesRef.setData(vwapPts);
  }
  if (volSeriesRef) {
    volSeriesRef.setData(
      state.bars.map((b) => ({
        time: b.time,
        value: b.volume,
        color: b.close >= b.open ? tk.signalBuy : tk.signalSell,
      }))
    );
  }
  if (fitAll && lwcChart) {
    lwcChart.timeScale().fitContent();
  }
  scheduleOverlaySync();
  if (state.indicators.osc) {
    renderOscillatorSubpane();
  }
}

function setTxt(id: string, txt: string): void {
  const el = document.getElementById(id);
  if (el) el.textContent = txt;
}

function syncIndicatorLegendUi(): void {
  const keys: (keyof IndicatorFlags)[] = ["amt", "smc", "trend", "trades", "osc"];
  let onCount = 0;
  for (const k of keys) {
    const isOn = state.indicators[k];
    if (isOn) onCount += 1;
    const row = document.querySelector<HTMLElement>(`.tv-ind-row[data-ind="${k}"]`);
    if (row) row.classList.toggle("is-hidden", !isOn);
    const eye = document.querySelector<HTMLButtonElement>(`button[data-toggle-ind="${k}"]`);
    if (eye) eye.textContent = isOn ? "👁" : "⊘";
  }
  const hdr = document.getElementById("tv-legend-toggle");
  const list = document.getElementById("tv-legend-list");
  if (hdr && list) {
    hdr.textContent = `${list.hidden ? "▸" : "▾"} Indicators (${onCount}/5)`;
  }
  const amtPhase = String(state.amtOverlays.phase || "—");
  const vpoc = Number(state.amtOverlays.vpoc || 0);
  setTxt("tv-amt-val", vpoc > 0 ? `${amtPhase} • $${fmtPx(vpoc)}` : state.indicators.amt ? "ON" : "OFF");
  setTxt("tv-smc-val", state.indicators.smc ? "ON" : "OFF");
  setTxt("tv-trend-val", state.indicators.trend ? "EMA+VWAP" : "OFF");
  const trCount = state.replay.active ? state.replay.trades.length : state.tradeMarkers.length;
  setTxt("tv-trades-val", `${trCount} trades`);
  setTxt("tv-osc-val", state.indicators.osc ? "ON" : "OFF");

  const subWrap = document.getElementById("subpane-wrap");
  if (subWrap) {
    subWrap.hidden = !state.indicators.osc;
  }
}

function applyReplayFrame(): void {
  if (!state.replay.active || state.replay.allBars.length === 0) return;
  const endIdx = Math.max(24, Math.min(state.replay.allBars.length, state.replay.cursor));
  const startIdx = Math.max(0, endIdx - 260);
  state.bars = state.replay.allBars.slice(startIdx, endIdx);

  const curBar = state.bars[state.bars.length - 1];
  const curTs = curBar ? curBar.time : 0;
  const closedSoFar = state.replay.trades.filter((t) => Number(t.closed_ts || 0) <= curTs);
  const lastClosed = closedSoFar.length > 0 ? closedSoFar[closedSoFar.length - 1] : null;
  const initCap = Number(state.replay.summary.initial_usd ?? 250);
  const eqNow = lastClosed ? Number(lastClosed.equity_after_usd ?? initCap) : initCap;
  const totTrades = Number(state.replay.summary.trades_count ?? state.replay.trades.length);
  const pf = Number(state.replay.summary.profit_factor ?? 0);
  const finalEq = Number(state.replay.summary.final_equity_usd ?? initCap);

  // Sync AMT overlays from the latest trade visible up to cursor (or preserve existing)
  const latestVisTrade = state.replay.trades
    .filter((t) => Number(t.opened_ts || 0) <= curTs)
    .slice(-1)[0];
  if (latestVisTrade && latestVisTrade.amt_context && typeof latestVisTrade.amt_context === "object") {
    const ac = latestVisTrade.amt_context as Record<string, unknown>;
    state.amtOverlays = {
      ...state.amtOverlays,
      phase: ac.phase,
      scenario: ac.scenario,
      vah: ac.pd_vah,
      val: ac.pd_val,
      vpoc: ac.vpoc,
      tpoc: ac.tpoc,
      poor_high: ac.poor_high,
      poor_low: ac.poor_low,
    };
  }

  setTxt(
    "replay-stats-readout",
    `Bar ${endIdx}/${state.replay.allBars.length} • Live EQ: $${eqNow.toFixed(2)} | Full Period: $${finalEq.toFixed(2)} (${totTrades}T, PF ${pf.toFixed(2)})`
  );
  const leg = document.getElementById("ohlc-hover-legend");
  if (leg && curBar) {
    leg.textContent = `[REPLAY] ${state.symbol} 1H • O ${fmtPx(curBar.open)}  H ${fmtPx(curBar.high)}  L ${fmtPx(curBar.low)}  C ${fmtPx(curBar.close)}  V ${curBar.volume.toFixed(1)}`;
  }

  syncIndicatorLegendUi();
  if (!lwcChart || !mainSeries) {
    buildChartInstance();
  } else {
    updateChartSeriesData(true);
  }
  renderBlotter();
}

async function refreshCandlesAndChart(): Promise<void> {
  if (state.replay.active) {
    buildChartInstance();
    syncIndicatorLegendUi();
    return;
  }
  const data = await fetchJson(`/api/v1/terminal/candles?symbol=${encodeURIComponent(state.symbol)}&timeframe=${encodeURIComponent(state.timeframe)}&limit=300`);
  const rawBars = Array.isArray(data.bars) ? (data.bars as Record<string, unknown>[]) : [];
  state.amtOverlays = (data.amt_overlays && typeof data.amt_overlays === "object" ? (data.amt_overlays as Record<string, unknown>) : {});
  state.tradeMarkers = Array.isArray(data.trade_markers) ? (data.trade_markers as Record<string, unknown>[]) : [];
  const seen = new Set<number>();
  state.bars = rawBars
    .map((b) => ({
      time: Number(b.time),
      open: Number(b.open),
      high: Number(b.high),
      low: Number(b.low),
      close: Number(b.close),
      volume: Number(b.volume ?? 0),
    }))
    .filter((b) => {
      if (!Number.isFinite(b.time) || seen.has(b.time)) return false;
      seen.add(b.time);
      return true;
    })
    .sort((a, b) => a.time - b.time);

  const leg = document.getElementById("ohlc-hover-legend");
  const last = state.bars[state.bars.length - 1];
  if (leg && last) {
    leg.textContent = `${state.symbol} ${state.timeframe} • O ${fmtPx(last.open)}  H ${fmtPx(last.high)}  L ${fmtPx(last.low)}  C ${fmtPx(last.close)}  V ${last.volume.toFixed(2)}`;
  }

  syncIndicatorLegendUi();
  if (state.activeModule === "CHART") {
    buildChartInstance();
  }
}

// ---------------------------------------------------------------------------
// Right Stream & Bottom Blotter
// ---------------------------------------------------------------------------
function renderRightStream(): void {
  const aiEl = document.getElementById("right-ai-brief");
  const alphaUl = document.getElementById("right-alpha-list");
  const radarUl = document.getElementById("right-radar-list");

  if (aiEl) {
    const verdict = String(state.aiBrief.verdict || "SCANNING...");
    const conv = Number(state.aiBrief.conviction_index ?? 0);
    const plan = (state.aiBrief.trade_plan || {}) as Record<string, unknown>;
    const bull = Array.isArray(state.aiBrief.bull_case) ? (state.aiBrief.bull_case as string[]) : [];
    const bear = Array.isArray(state.aiBrief.bear_case) ? (state.aiBrief.bear_case as string[]) : [];
    const vCls = verdict.includes("LONG") ? "badge-buy" : verdict.includes("SHORT") || verdict.includes("HALT") ? "badge-sell" : "badge-warn";
    aiEl.innerHTML = `
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:4px">
        <strong>${escHtml(state.aiBrief.symbol || state.symbol)} // AI CONV ${conv}/100</strong>
        <span class="term-badge ${vCls}">${escHtml(verdict)}</span>
      </div>
      <div class="term-muted" style="margin-bottom:3px">SL $${fmtPx(plan.stop_loss)} • BEP Trig $${fmtPx(plan.early_bep_trigger_035r)} • TP2 $${fmtPx(plan.take_profit_225r)}</div>
      <div class="pos-txt" style="font-size:10px">+ ${escHtml(bull[0] || "Evaluating multi-venue confluence...")}</div>
      <div class="neg-txt" style="font-size:10px">- ${escHtml(bear[0] || "Monitoring adverse liquidity...")}</div>
    `;
  }

  if (alphaUl) {
    const cands = Array.isArray(state.alphaData.candidates) ? (state.alphaData.candidates as Record<string, unknown>[]) : [];
    alphaUl.innerHTML = cands
      .slice(0, 7)
      .map(
        (c) => `<li class="feed-item" data-stream-sym="${escHtml(c.symbol)}">
          <div style="display:flex;justify-content:space-between"><strong>${escHtml(c.symbol)}</strong><span class="term-badge badge-buy">RANK ${Number(c.ranking_index ?? 0)}</span></div>
          <div class="term-muted">${escHtml(c.directional_thesis)} • $${fmtPx(c.mark_price)} • SL $${fmtPx(c.invalidation_price)}</div>
        </li>`
      )
      .join("");
    alphaUl.querySelectorAll<HTMLElement>("[data-stream-sym]").forEach((li) => {
      li.addEventListener("click", () => {
        const s = li.dataset.streamSym;
        if (s) void selectSymbol(s);
      });
    });
  }

  if (radarUl) {
    const items = Array.isArray(state.radarData.items) ? (state.radarData.items as Record<string, unknown>[]) : [];
    radarUl.innerHTML =
      items
        .slice(0, 8)
        .map(
          (it) => `<li class="feed-item">
            <div style="font-weight:600">${escHtml(it.headline)}</div>
            <div class="term-muted">${escHtml(it.primary_source)} • ${escHtml(String(it.published_at_utc || "").slice(11, 16))}Z</div>
          </li>`
        )
        .join("") || `<li class="feed-item term-muted">No live RSS headlines cached yet.</li>`;
  }
}

function renderBlotter(): void {
  const box = document.getElementById("blotter-content");
  const pill = document.getElementById("blotter-summary-pill");
  if (!box) return;

  if (pill) {
    const upnl = Number(state.paperData.unrealized_pnl_usd ?? 0);
    const ap = (state.paperData.autopilot || {}) as Record<string, unknown>;
    const rt = (state.paperData.routing || {}) as Record<string, unknown>;
    const rtMode = String(rt.mode || "PAPER_DEMO");
    pill.textContent = `${rtMode} • EQ: $${Number(state.paperData.equity_usd ?? 10000).toFixed(2)} (uPnL ${upnl >= 0 ? "+" : ""}$${upnl.toFixed(2)}) • SLOTS: ${Number(state.paperData.open_positions_count ?? 0)}/6 • CYCLES: ${Number(ap.cycles_completed ?? 0)}`;
  }

  const apObj = (state.paperData.autopilot || {}) as Record<string, unknown>;
  if (typeof apObj.enabled === "boolean") {
    state.autopilotEnabled = apObj.enabled;
    const apBtn = document.getElementById("gm-autopilot-btn");
    if (apBtn) {
      apBtn.textContent = state.autopilotEnabled ? "AUTO-PILOT: ON" : "AUTO-PILOT: PAUSED";
      apBtn.classList.toggle("is-on", state.autopilotEnabled);
    }
  }

  if (state.activeBlotter === "positions") {
    const orders = Array.isArray(state.paperData.orders) ? (state.paperData.orders as Record<string, unknown>[]) : [];
    box.innerHTML = `<table class="term-table"><thead><tr><th>TIME</th><th>CLOID</th><th>SYM</th><th>SIDE</th><th class="num">NOTIONAL</th><th class="num">FILL PX</th><th class="num">SL / BEP</th><th class="num">UPNL</th><th>STATUS</th><th>NOTE</th></tr></thead><tbody>
      ${orders.slice(0, 12).map((o) => {
        const up = o.unrealized_pnl_usd != null ? Number(o.unrealized_pnl_usd) : null;
        return `<tr><td>${escHtml(String(o.created_at || "").slice(11, 19))}Z</td><td>${escHtml(o.cloid)}</td><td><strong>${escHtml(o.symbol)}</strong></td><td class="${o.side === "BUY" ? "pos-txt" : "neg-txt"}">${escHtml(o.side)}</td><td class="num">${fmtUsdCompact(o.notional_usd)}</td><td class="num">$${fmtPx(o.fill_price)}</td><td class="num">$${fmtPx(o.stop_loss)}</td><td class="num ${up != null ? (up >= 0 ? "pos-txt" : "neg-txt") : ""}">${up != null ? `${up >= 0 ? "+" : ""}$${up.toFixed(2)}` : "—"}</td><td><span class="term-badge ${o.status === "REJECTED" || o.status === "CLOSED_SL" ? "badge-sell" : "badge-buy"}">${escHtml(o.status)}</span></td><td class="term-muted">${escHtml(o.rejection_code || o.rationale)}</td></tr>`;
      }).join("") || `<tr><td colspan="10" class="term-muted">24/7 Keyless Auto-Pilot active — scanning every 20s (or click [Run Auto] in Right Stream).</td></tr>`}
    </tbody></table>`;
  } else if (state.activeBlotter === "ticket") {
    const focusPx = Number(state.watchlist.find((w) => w.symbol === state.symbol)?.price ?? 0);
    const defaultSl = state.ticketPrefill.stopLoss > 0 ? state.ticketPrefill.stopLoss : focusPx > 0 ? Number((focusPx * (state.ticketPrefill.side === "BUY" ? 0.98 : 1.02)).toFixed(4)) : 100;
    box.innerHTML = `
      <form id="paper-ticket-form" class="ticket-form">
        <div class="ticket-field"><label for="tkt-sym">SYMBOL</label><input id="tkt-sym" class="term-input" value="${escHtml(state.symbol)}" readonly /></div>
        <div class="ticket-field"><label for="tkt-side">SIDE</label><select id="tkt-side" class="term-select"><option value="BUY" ${state.ticketPrefill.side === "BUY" ? "selected" : ""}>BUY / LONG</option><option value="SELL" ${state.ticketPrefill.side === "SELL" ? "selected" : ""}>SELL / SHORT</option></select></div>
        <div class="ticket-field"><label for="tkt-ntl">NOTIONAL USD</label><input id="tkt-ntl" type="number" step="50" min="50" max="5000" class="term-input" value="${state.ticketPrefill.notionalUsd}" /></div>
        <div class="ticket-field"><label for="tkt-sl">MANDATORY STOP-LOSS</label><input id="tkt-sl" type="number" step="0.0001" class="term-input" value="${defaultSl}" /></div>
        <button type="submit" class="term-btn term-btn-primary">SUBMIT PAPER ORDER [RISK GATE]</button>
        <span class="term-muted">${escHtml(state.ticketPrefill.feedback || `Ref Mark: $${fmtPx(focusPx)} • Mode: PAPER ONLY`)}</span>
      </form>
    `;
    box.querySelector<HTMLFormElement>("#paper-ticket-form")?.addEventListener("submit", (ev) => {
      ev.preventDefault();
      const side = (document.getElementById("tkt-side") as HTMLSelectElement).value;
      const ntl = Number((document.getElementById("tkt-ntl") as HTMLInputElement).value);
      const sl = Number((document.getElementById("tkt-sl") as HTMLInputElement).value);
      void submitPaperTicket(side, ntl, sl);
    });
  } else if (state.activeBlotter === "agents") {
    const agents = Array.isArray(state.agentsData.agents) ? (state.agentsData.agents as Record<string, unknown>[]) : [];
    box.innerHTML = `<table class="term-table"><thead><tr><th>CODE</th><th>AGENT</th><th>STATUS</th><th>OBSERVATION</th><th class="num">LATENCY</th></tr></thead><tbody>
      ${agents.map((a) => `<tr><td><strong>${escHtml(a.code)}</strong></td><td>${escHtml(a.name)}</td><td><span class="term-badge ${a.paused ? "badge-warn" : "badge-buy"}">${a.paused ? "PAUSED" : escHtml(a.status)}</span></td><td>${escHtml(a.last_observation)}</td><td class="num">${Number(a.last_latency_ms ?? 0).toFixed(1)}ms</td></tr>`).join("")}
    </tbody></table>`;
  } else if (state.activeBlotter === "replay") {
    const rTrades = state.replay.trades;
    box.innerHTML = `<table class="term-table term-table-compact"><thead><tr><th>ID</th><th>OPEN UTC</th><th>SIDE</th><th>MODE</th><th>TIER</th><th class="num">ENTRY</th><th class="num">EXIT</th><th class="num">R</th><th class="num">PNL</th><th class="num">EQUITY</th><th>AMT &amp; CONFLUENCE ANALYSIS</th></tr></thead><tbody>
      ${rTrades
        .map((tr) => {
          const amtCtx = (tr.amt_context || {}) as Record<string, unknown>;
          const rVal = Number(tr.realized_r ?? 0);
          const pnl = Number(tr.pnl_usd ?? 0);
          const sel = state.replay.selectedTradeId === String(tr.trade_id || "");
          return `<tr class="wl-row ${sel ? "is-selected" : ""}" data-replay-tid="${escHtml(tr.trade_id)}">
            <td><strong>${escHtml(tr.trade_id)}</strong></td>
            <td class="term-muted">${escHtml(String(tr.opened_at_utc || "").slice(0, 16).replace("T", " "))}</td>
            <td class="${tr.side === "LONG" ? "pos-txt" : "neg-txt"}">${escHtml(tr.side)}</td>
            <td><span class="term-badge">${escHtml(tr.strategy_mode)}</span></td>
            <td>${escHtml(tr.conviction_tier)}</td>
            <td class="num">$${fmtPx(tr.entry_price)}</td>
            <td class="num">$${fmtPx(tr.exit_price)}</td>
            <td class="num ${rVal >= 0 ? "pos-txt" : "neg-txt"}">${rVal >= 0 ? "+" : ""}${rVal.toFixed(2)}R</td>
            <td class="num ${pnl >= 0 ? "pos-txt" : "neg-txt"}">${pnl >= 0 ? "+" : ""}$${pnl.toFixed(2)}</td>
            <td class="num">$${Number(tr.equity_after_usd ?? 0).toFixed(2)}</td>
            <td class="term-muted">${escHtml(amtCtx.phase || "—")} [${escHtml(amtCtx.scenario || "—")}] • ${escHtml(tr.exit_reason)}</td>
          </tr>`;
        })
        .join("") || `<tr><td colspan="11" class="term-muted">Click [▶ Replay] in the Chart toolbar and press [Load] to run 100% Backtest-Parity Replay with full AMT + V22 trade analysis.</td></tr>`}
    </tbody></table>`;
    box.querySelectorAll<HTMLTableRowElement>("tr[data-replay-tid]").forEach((row) => {
      row.addEventListener("click", () => {
        const tid = row.dataset.replayTid || "";
        const found = state.replay.trades.find((x) => String(x.trade_id || "") === tid);
        if (!found) return;
        state.replay.selectedTradeId = tid;
        const targetTs = Number(found.opened_ts || 0);
        const idx = state.replay.allBars.findIndex((b) => b.time >= targetTs);
        if (idx >= 24) {
          state.replay.cursor = Math.min(state.replay.allBars.length, idx + 45);
          applyReplayFrame();
        } else {
          renderOverlayCanvas();
          renderBlotter();
        }
      });
    });
  } else {
    box.innerHTML = `<table class="term-table"><thead><tr><th>UTC</th><th>SYM</th><th>TYPE</th><th>AGENT</th><th>SUMMARY</th></tr></thead><tbody>
      ${state.memoryList.map((m) => `<tr><td class="term-muted">${escHtml(String(m.timestamp_utc || "").slice(11, 19))}Z</td><td><strong>${escHtml(m.symbol)}</strong></td><td><span class="term-badge">${escHtml(m.record_type)}</span></td><td>${escHtml(m.agent_id)}</td><td>${escHtml(m.summary)}</td></tr>`).join("") || `<tr><td colspan="5" class="term-muted">Agent observations &amp; post-trade outcomes populate here automatically.</td></tr>`}
    </tbody></table>`;
  }
}

async function submitPaperTicket(side: string, notionalUsd: number, stopLoss: number): Promise<void> {
  const cloid = `mrx-${Date.now()}-${Math.floor(Math.random() * 1000)}`;
  try {
    const res = await fetchJson("/api/v1/terminal/paper/orders", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        cloid,
        symbol: state.symbol,
        side,
        notional_usd: notionalUsd,
        stop_loss: stopLoss,
        requested_mode: "PAPER",
        strategy_id: "OPERATOR_PAPER_TICKET",
        rationale: `Manual ${side} ${state.symbol} paper ticket`,
      }),
    });
    if (res.approved) {
      state.ticketPrefill.feedback = `FILLED PAPER #${String(res.cloid)} @ $${fmtPx(res.fill_price)} (Fee $${Number(res.fee_usd ?? 0).toFixed(2)})`;
    } else {
      state.ticketPrefill.feedback = `REJECTED [${String(res.rejection_code)}]: ${String(res.detail)}`;
    }
    state.paperData = await fetchJson("/api/v1/terminal/paper/summary");
    renderBlotter();
  } catch (err) {
    state.ticketPrefill.feedback = `Order error: ${String(err)}`;
    renderBlotter();
  }
}

// ---------------------------------------------------------------------------
// Active Module Switcher
// ---------------------------------------------------------------------------
async function renderActiveModule(): Promise<void> {
  const mySeq = ++activeRenderSeq;
  const targetMod = state.activeModule;
  const chartStage = document.getElementById("mod-view-CHART");
  const dynStage = document.getElementById("mod-view-DYNAMIC");
  const hdr = document.getElementById("dynamic-module-header");
  const body = document.getElementById("dynamic-module-body");
  if (!chartStage || !dynStage || !hdr || !body) return;

  document.querySelectorAll<HTMLButtonElement>(".mod-tab").forEach((btn) => {
    const active = btn.dataset.mod === targetMod;
    btn.classList.toggle("is-active", active);
    btn.setAttribute("aria-selected", active ? "true" : "false");
  });
  syncUrlState();

  const chartControls = document.getElementById("ctx-chart-controls");
  if (chartControls) {
    chartControls.hidden = targetMod !== "CHART";
  }

  if (targetMod === "CHART") {
    chartStage.hidden = false;
    dynStage.hidden = true;
    await refreshCandlesAndChart();
    return;
  }

  chartStage.hidden = true;
  dynStage.hidden = false;
  hdr.innerHTML = `<span>Loading ${escHtml(targetMod)} intelligence...</span>`;
  body.innerHTML = `<div class="term-box term-muted">Querying verified telemetry for ${escHtml(state.symbol)}...</div>`;

  const symQ = `symbol=${encodeURIComponent(state.symbol)}`;
  try {
    if (targetMod === "MKT") {
      const norm = await fetchJson(`/api/v1/terminal/normalized-performance?timeframe=${encodeURIComponent(state.timeframe === "1D" ? "1D" : "1H")}`);
      if (mySeq !== activeRenderSeq) return;
      renderMktModule(hdr, body, norm, state.watchlist, (s) => void selectSymbol(s));
    } else if (targetMod === "LIQ") {
      const [liq, liqOrd] = await Promise.all([fetchJson(`/api/v1/terminal/liquidity?${symQ}`), fetchJson(`/api/v1/terminal/liquidations?${symQ}`)]);
      if (mySeq !== activeRenderSeq) return;
      renderLiqModule(hdr, body, liq, liqOrd);
    } else if (targetMod === "FLOW") {
      const d = await fetchJson(`/api/v1/terminal/footprint?${symQ}`);
      if (mySeq !== activeRenderSeq) return;
      renderFlowModule(hdr, body, d);
    } else if (targetMod === "DERIV") {
      const d = await fetchJson(`/api/v1/terminal/derivatives?${symQ}`);
      if (mySeq !== activeRenderSeq) return;
      renderDerivModule(hdr, body, d);
    } else if (targetMod === "OPT") {
      const d = await fetchJson(`/api/v1/terminal/options?${symQ}`);
      if (mySeq !== activeRenderSeq) return;
      renderOptModule(hdr, body, d);
    } else if (targetMod === "XVEN") {
      const d = await fetchJson(`/api/v1/terminal/venues?${symQ}`);
      if (mySeq !== activeRenderSeq) return;
      renderXvenModule(hdr, body, d);
    } else if (targetMod === "CAP") {
      const d = await fetchJson("/api/v1/terminal/capital-flows");
      if (mySeq !== activeRenderSeq) return;
      renderCapModule(hdr, body, d);
    } else if (targetMod === "WHALE") {
      const d = await fetchJson(`/api/v1/terminal/whales?${symQ}`);
      if (mySeq !== activeRenderSeq) return;
      renderWhaleModule(hdr, body, d);
    } else if (targetMod === "RADAR") {
      const d = await fetchJson("/api/v1/terminal/radar");
      if (mySeq !== activeRenderSeq) return;
      state.radarData = d;
      renderRadarModule(hdr, body, state.radarData);
    } else if (targetMod === "MEM") {
      const mem = await fetchJson(`/api/v1/terminal/memory?${symQ}`);
      if (mySeq !== activeRenderSeq) return;
      state.memoryList = Array.isArray(mem.stored_memories) ? (mem.stored_memories as Record<string, unknown>[]) : [];
      renderMemModule(hdr, body, mem);
    } else if (targetMod === "REGIME") {
      const d = await fetchJson(`/api/v1/terminal/regime?${symQ}`);
      if (mySeq !== activeRenderSeq) return;
      renderRegimeModule(hdr, body, d);
    } else if (targetMod === "FUND") {
      const d = await fetchJson(`/api/v1/terminal/fundamentals?${symQ}`);
      if (mySeq !== activeRenderSeq) return;
      renderFundModule(hdr, body, d);
    } else if (targetMod === "LAB") {
      const d = await fetchJson("/api/v1/terminal/lab");
      if (mySeq !== activeRenderSeq) return;
      renderLabModule(hdr, body, d);
    } else if (targetMod === "ORACLE") {
      const d = await fetchJson(`/api/v1/terminal/oracle?${symQ}&timeframe=${encodeURIComponent(state.timeframe)}`);
      if (mySeq !== activeRenderSeq) return;
      renderOracleModule(hdr, body, d);
    } else if (targetMod === "ALPHA") {
      const d = await fetchJson("/api/v1/terminal/alpha");
      if (mySeq !== activeRenderSeq) return;
      state.alphaData = d;
      renderAlphaModule(hdr, body, state.alphaData, (sym, side, sl) => {
        state.symbol = sym;
        state.ticketPrefill = { side, notionalUsd: 500, stopLoss: sl, takeProfit: 0, feedback: `Staged from ALPHA (${sym} ${side})` };
        activateBlotterTab("ticket");
      });
    } else if (targetMod === "AGENT") {
      const d = await fetchJson(`/api/v1/terminal/agents?${symQ}`);
      if (mySeq !== activeRenderSeq) return;
      state.agentsData = d;
      renderAgentModule(hdr, body, state.agentsData, (agentId, nextPaused) => {
        void (async () => {
          await fetchJson(`/api/v1/terminal/agents/${encodeURIComponent(agentId)}/pause`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ paused: nextPaused }),
          });
          await renderActiveModule();
        })();
      });
    } else if (targetMod === "RISK") {
      const [d, brief] = await Promise.all([
        fetchJson("/api/v1/terminal/paper/summary"),
        fetchJson(`/api/v1/terminal/ai-brief?${symQ}`),
      ]);
      if (mySeq !== activeRenderSeq) return;
      state.paperData = d;
      state.aiBrief = brief;
      renderRightStream();
      renderBlotter();
      renderRiskModule(hdr, body, state.paperData, state.aiBrief, {
        onOpenTicketTab: () => activateBlotterTab("ticket"),
        onSetRoutingMode: async (mode: string) => {
          const res = await fetchJson("/api/v1/terminal/execution/mode", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ mode }),
          });
          if (res.ok !== false) {
            await renderActiveModule();
          }
          return res;
        },
        onConfigureDemo: async (initialUsd: number, riskPct: number, riskProfile: string, resetLedger: boolean) => {
          const res = await fetchJson("/api/v1/terminal/paper/configure", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ initial_usd: initialUsd, risk_pct: riskPct, risk_profile: riskProfile, reset_ledger: resetLedger }),
          });
          await renderActiveModule();
          return res;
        },
        onRunAutoCycle: async () => {
          await fetchJson("/api/v1/terminal/automation/run-now", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ focus_symbol: state.symbol }),
          });
          await Promise.allSettled([renderActiveModule(), refreshBackgroundStreams()]);
        },
      });
    }
  } catch (err) {
    if (mySeq === activeRenderSeq) {
      body.innerHTML = `<div class="term-box neg-txt">Module telemetry error: ${escHtml(err)}</div>`;
    }
  }
}

async function selectSymbol(sym: string): Promise<void> {
  state.symbol = sym.toUpperCase();
  state.pendingAnchor = null;
  await Promise.allSettled([refreshMarketOverview(), renderActiveModule(), refreshBackgroundStreams()]);
  if (state.activeBlotter === "ticket") renderBlotter();
}

function activateBlotterTab(tab: string): void {
  state.activeBlotter = tab;
  document.getElementById("pane-bottom")?.classList.remove("is-collapsed");
  document.getElementById("term-workspace")?.classList.remove("expand-center");
  document.getElementById("toggle-bottom-btn")?.classList.add("is-on");
  document.querySelectorAll<HTMLButtonElement>(".blot-tab").forEach((b) => {
    b.classList.toggle("is-active", b.dataset.blot === tab);
  });
  renderBlotter();
}

// ---------------------------------------------------------------------------
// Command Palette (⌘K / /)
// ---------------------------------------------------------------------------
function openCommandPalette(): void {
  const modal = document.getElementById("cmd-palette-modal");
  const input = document.getElementById("cmd-search-input") as HTMLInputElement | null;
  if (!modal || !input) return;
  modal.hidden = false;
  input.value = "";
  renderCommandResults("");
  input.focus();
}

function closeCommandPalette(): void {
  const modal = document.getElementById("cmd-palette-modal");
  if (modal) modal.hidden = true;
}

function renderCommandResults(query: string): void {
  const ul = document.getElementById("cmd-results-list");
  if (!ul) return;
  const q = query.trim().toUpperCase();
  const items: { kind: string; key: string; desc: string }[] = [];

  for (const m of MODULE_META) {
    if (!q || m.code.includes(q) || m.label.toUpperCase().includes(q)) {
      items.push({ kind: "MOD", key: m.code, desc: m.label });
    }
  }
  for (const w of state.watchlist) {
    const sym = String(w.symbol);
    if (!q || sym.includes(q) || String(w.name).toUpperCase().includes(q)) {
      items.push({ kind: "SYM", key: sym, desc: `${String(w.name)} • $${fmtPx(w.price)}` });
    }
  }

  ul.innerHTML = items
    .slice(0, 14)
    .map(
      (it) => `<li class="cmd-item" data-cmd-kind="${escHtml(it.kind)}" data-cmd-key="${escHtml(it.key)}">
        <span><strong>[${escHtml(it.kind)}] ${escHtml(it.key)}</strong></span>
        <span class="term-muted">${escHtml(it.desc)}</span>
      </li>`
    )
    .join("");

  ul.querySelectorAll<HTMLElement>("[data-cmd-key]").forEach((li) => {
    li.addEventListener("click", () => {
      const kind = li.dataset.cmdKind;
      const key = li.dataset.cmdKey || "";
      closeCommandPalette();
      if (kind === "MOD") {
        state.activeModule = key;
        void renderActiveModule();
      } else {
        void selectSymbol(key);
      }
    });
  });
}

// ---------------------------------------------------------------------------
// Event Wiring & Startup Loop
// ---------------------------------------------------------------------------
function bindEvents(): void {
  document.querySelectorAll<HTMLButtonElement>(".mod-tab").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.activeModule = btn.dataset.mod || "CHART";
      void renderActiveModule();
    });
  });

  document.querySelectorAll<HTMLButtonElement>(".blot-tab").forEach((btn) => {
    btn.addEventListener("click", () => activateBlotterTab(btn.dataset.blot || "positions"));
  });

  document.querySelectorAll<HTMLElement>("[data-wl-sort]").forEach((th) => {
    th.addEventListener("click", () => {
      state.wlSortKey = th.dataset.wlSort || "vol";
      renderWatchlist();
    });
  });

  document.getElementById("wl-filter-input")?.addEventListener("input", (ev) => {
    state.wlFilter = (ev.target as HTMLInputElement).value;
    renderWatchlist();
  });

  document.getElementById("ctx-tf-select")?.addEventListener("change", (ev) => {
    state.timeframe = (ev.target as HTMLSelectElement).value;
    void renderActiveModule();
  });

  document.getElementById("ctx-chart-type")?.addEventListener("change", (ev) => {
    state.chartType = (ev.target as HTMLSelectElement).value;
    if (state.activeModule === "CHART") buildChartInstance();
  });

  document.getElementById("ctx-scale-select")?.addEventListener("change", (ev) => {
    state.scaleMode = (ev.target as HTMLSelectElement).value;
    if (state.activeModule === "CHART") buildChartInstance();
  });

  document.getElementById("ctx-draw-tool")?.addEventListener("change", (ev) => {
    state.drawTool = (ev.target as HTMLSelectElement).value;
    state.pendingAnchor = null;
    if (overlayCanvas) {
      overlayCanvas.classList.toggle("is-drawing", state.drawTool !== "cursor");
    }
  });

  document.getElementById("ctx-undo-draw-btn")?.addEventListener("click", () => {
    const list = loadDrawings();
    list.pop();
    saveDrawings(list);
    renderOverlayCanvas();
  });

  document.getElementById("ctx-clear-draw-btn")?.addEventListener("click", () => {
    saveDrawings([]);
    renderOverlayCanvas();
  });

  // TradingView-Style Top-Left Indicator Legend (5 individual eye toggles)
  document.getElementById("tv-legend-toggle")?.addEventListener("click", () => {
    const list = document.getElementById("tv-legend-list");
    if (!list) return;
    list.hidden = !list.hidden;
    syncIndicatorLegendUi();
  });
  document.querySelectorAll<HTMLButtonElement>("button[data-toggle-ind]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const key = btn.dataset.toggleInd as keyof IndicatorFlags | undefined;
      if (!key) return;
      state.indicators[key] = !state.indicators[key];
      saveIndicatorFlags(state.indicators);
      syncIndicatorLegendUi();
      if (key === "trend" || key === "osc") {
        setTimeout(() => buildChartInstance(), 20);
      } else {
        renderOverlayCanvas();
      }
    });
  });
  syncIndicatorLegendUi();

  // ▶ Replay Bar-by-Bar Strategy Engine (100% Backtest Parity)
  const replayBar = document.getElementById("replay-control-bar");
  const stopReplayTimer = (): void => {
    if (state.replay.timerId) {
      window.clearInterval(state.replay.timerId);
      state.replay.timerId = 0;
    }
    state.replay.playing = false;
    const playBtn = document.getElementById("replay-play-btn");
    if (playBtn) playBtn.textContent = "▶ Play";
  };

  document.getElementById("ctx-replay-btn")?.addEventListener("click", () => {
    if (!replayBar) return;
    replayBar.hidden = !replayBar.hidden;
    document.getElementById("ctx-replay-btn")?.classList.toggle("is-on", !replayBar.hidden);
  });

  document.getElementById("replay-speed-select")?.addEventListener("change", (ev) => {
    state.replay.speed = Math.max(1, Number((ev.target as HTMLSelectElement).value || 5));
  });

  document.getElementById("replay-load-btn")?.addEventListener("click", () => {
    void (async () => {
      stopReplayTimer();
      const period = (document.getElementById("replay-period-select") as HTMLSelectElement | null)?.value || "3M";
      const cap = Number((document.getElementById("replay-cap-select") as HTMLSelectElement | null)?.value || 250);
      setTxt("replay-stats-readout", `Loading ${state.symbol} ${period} parity replay...`);
      const data = await fetchJson(
        `/api/v1/terminal/replay?symbol=${encodeURIComponent(state.symbol)}&period=${encodeURIComponent(period)}&initial_usd=${encodeURIComponent(String(cap))}`
      );
      const rawBars = Array.isArray(data.bars) ? (data.bars as Record<string, unknown>[]) : [];
      state.replay.allBars = rawBars.map((b) => ({
        time: Number(b.time),
        open: Number(b.open),
        high: Number(b.high),
        low: Number(b.low),
        close: Number(b.close),
        volume: Number(b.volume ?? 1),
      }));
      state.replay.trades = Array.isArray(data.trades) ? (data.trades as Record<string, unknown>[]) : [];
      state.replay.summary = data;
      state.replay.active = true;
      state.replay.selectedTradeId = state.replay.trades.length > 0 ? String(state.replay.trades[0].trade_id || "") : "";
      // Show full period immediately so 100% of backtest trades are visible & clickable; Play starts from bar 120!
      state.replay.cursor = state.replay.allBars.length;
      activateBlotterTab("replay");
      applyReplayFrame();
    })();
  });

  document.getElementById("replay-play-btn")?.addEventListener("click", () => {
    if (!state.replay.active || state.replay.allBars.length === 0) return;
    if (state.replay.playing) {
      stopReplayTimer();
      return;
    }
    if (state.replay.cursor >= state.replay.allBars.length) {
      state.replay.cursor = Math.min(state.replay.allBars.length, 120);
    }
    state.replay.playing = true;
    const playBtn = document.getElementById("replay-play-btn");
    if (playBtn) playBtn.textContent = "❚❚ Pause";
    state.replay.timerId = window.setInterval(() => {
      const step = Math.max(1, Math.round(state.replay.speed / 4));
      state.replay.cursor = Math.min(state.replay.allBars.length, state.replay.cursor + step);
      applyReplayFrame();
      if (state.replay.cursor >= state.replay.allBars.length) {
        stopReplayTimer();
      }
    }, 120);
  });

  document.getElementById("replay-step-btn")?.addEventListener("click", () => {
    if (!state.replay.active) return;
    stopReplayTimer();
    state.replay.cursor = Math.min(state.replay.allBars.length, state.replay.cursor + 1);
    applyReplayFrame();
  });

  document.getElementById("replay-exit-btn")?.addEventListener("click", () => {
    stopReplayTimer();
    state.replay.active = false;
    state.replay.selectedTradeId = "";
    if (replayBar) replayBar.hidden = true;
    document.getElementById("ctx-replay-btn")?.classList.remove("is-on");
    void refreshCandlesAndChart();
    activateBlotterTab("positions");
  });

  document.getElementById("ctx-fullscreen-btn")?.addEventListener("click", () => {
    const box = document.getElementById("chart-fullscreen-box") || document.getElementById("pane-center");
    if (!document.fullscreenElement && box?.requestFullscreen) {
      void box.requestFullscreen();
    } else if (document.exitFullscreen) {
      void document.exitFullscreen();
    }
  });

  const ws = document.getElementById("term-workspace");
  const paneBottom = document.getElementById("pane-bottom");
  const leftBtn = document.getElementById("toggle-left-btn");
  const rightBtn = document.getElementById("toggle-right-btn");
  const bottomBtn = document.getElementById("toggle-bottom-btn");

  const refitAfterPaneToggle = (): void => {
    setTimeout(() => {
      if (state.activeModule === "CHART") {
        buildChartInstance();
        renderOscillatorSubpane();
        renderOverlayCanvas();
      } else {
        void renderActiveModule();
      }
    }, 45);
  };

  leftBtn?.addEventListener("click", () => {
    if (!ws) return;
    const isHidden = ws.classList.toggle("hide-left");
    leftBtn.classList.toggle("is-on", !isHidden);
    refitAfterPaneToggle();
  });
  rightBtn?.addEventListener("click", () => {
    if (!ws) return;
    const isHidden = ws.classList.toggle("hide-right");
    rightBtn.classList.toggle("is-on", !isHidden);
    refitAfterPaneToggle();
  });
  bottomBtn?.addEventListener("click", () => {
    if (!paneBottom || !ws) return;
    const isCollapsed = paneBottom.classList.toggle("is-collapsed");
    ws.classList.toggle("expand-center", isCollapsed);
    bottomBtn.classList.toggle("is-on", !isCollapsed);
    refitAfterPaneToggle();
  });

  document.getElementById("gm-autopilot-btn")?.addEventListener("click", () => {
    void (async () => {
      const next = !state.autopilotEnabled;
      await fetchJson("/api/v1/terminal/automation/toggle", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ enabled: next }),
      });
      state.paperData = await fetchJson("/api/v1/terminal/paper/summary");
      renderBlotter();
    })();
  });

  document.getElementById("run-auto-cycle-btn")?.addEventListener("click", (ev) => {
    const btn = ev.currentTarget as HTMLButtonElement;
    btn.textContent = "Running...";
    void (async () => {
      try {
        await fetchJson("/api/v1/terminal/automation/run-now", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ focus_symbol: state.symbol }),
        });
        await refreshBackgroundStreams();
        if (state.activeModule === "RISK" || state.activeModule === "AGENT") {
          await renderActiveModule();
        }
      } finally {
        btn.textContent = "Run Auto";
      }
    })();
  });

  document.getElementById("gm-killswitch-btn")?.addEventListener("click", () => {
    void (async () => {
      const next = !state.killSwitchActive;
      await fetchJson("/api/v1/terminal/risk/kill-switch", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ active: next, reason: next ? "Emergency operator halt" : "Operator resumed paper desk" }),
      });
      await refreshMarketOverview();
      state.paperData = await fetchJson("/api/v1/terminal/paper/summary");
      renderBlotter();
    })();
  });

  document.getElementById("open-cmd-btn")?.addEventListener("click", openCommandPalette);
  document.getElementById("cmd-close-btn")?.addEventListener("click", closeCommandPalette);
  document.getElementById("cmd-search-input")?.addEventListener("input", (ev) => {
    renderCommandResults((ev.target as HTMLInputElement).value);
  });

  window.addEventListener("keydown", (ev) => {
    const tag = (ev.target as HTMLElement | null)?.tagName || "";
    if ((ev.metaKey || ev.ctrlKey) && ev.key.toLowerCase() === "k") {
      ev.preventDefault();
      openCommandPalette();
    } else if (ev.key === "/" && tag !== "INPUT" && tag !== "SELECT" && tag !== "TEXTAREA") {
      ev.preventDefault();
      openCommandPalette();
    } else if (ev.key === "Escape") {
      closeCommandPalette();
      const boot = document.getElementById("boot-console-overlay");
      if (boot && !boot.hidden) boot.hidden = true;
    } else if (ev.key.toLowerCase() === "f" && tag !== "INPUT" && tag !== "SELECT") {
      document.getElementById("ctx-fullscreen-btn")?.click();
    }
  });

  window.addEventListener("resize", () => {
    const container = document.getElementById("lwc-main-container");
    if (lwcChart && container && state.activeModule === "CHART") {
      lwcChart.resize(Math.max(320, container.clientWidth), Math.max(200, container.clientHeight));
      renderOverlayCanvas();
      renderOscillatorSubpane();
    }
  });
}

async function refreshBackgroundStreams(): Promise<void> {
  try {
    const [ai, alpha, paper, agents, mem] = await Promise.all([
      fetchJson(`/api/v1/terminal/ai-brief?symbol=${encodeURIComponent(state.symbol)}`),
      fetchJson("/api/v1/terminal/alpha"),
      fetchJson("/api/v1/terminal/paper/summary"),
      fetchJson(`/api/v1/terminal/agents?symbol=${encodeURIComponent(state.symbol)}`),
      fetchJson(`/api/v1/terminal/memory?symbol=${encodeURIComponent(state.symbol)}`),
    ]);
    state.aiBrief = ai;
    state.alphaData = alpha;
    state.paperData = paper;
    state.agentsData = agents;
    state.memoryList = Array.isArray(mem.stored_memories) ? (mem.stored_memories as Record<string, unknown>[]) : [];
    renderRightStream();
    renderBlotter();
  } catch {
    // Keep prior cached telemetry on transient poll failure
  }
}

async function hydrateAuthProfileBadge(): Promise<void> {
  const btn = document.getElementById("gm-wallet-btn");
  if (!btn) return;
  try {
    const token = window.localStorage.getItem("meridix_access_token") || "";
    if (!token) {
      btn.textContent = "Wallet / Auth";
      btn.classList.remove("is-on");
      return;
    }
    // Skip network call if JWT is already expired (prevents 401 console error)
    try {
      const parts = token.split(".");
      if (parts.length === 3) {
        const payload = JSON.parse(atob(parts[1].replace(/-/g, "+").replace(/_/g, "/"))) as { exp?: number };
        if (payload.exp && payload.exp * 1000 <= Date.now() + 5000) {
          window.localStorage.removeItem("meridix_access_token");
          btn.textContent = "Wallet / Auth";
          btn.classList.remove("is-on");
          return;
        }
      }
    } catch {
      // Malformed token -> clear locally
      window.localStorage.removeItem("meridix_access_token");
      btn.textContent = "Wallet / Auth";
      btn.classList.remove("is-on");
      return;
    }
    const resp = await fetch("/api/v1/meridix/me", {
      headers: { Authorization: `Bearer ${token}` },
    });
    if (!resp.ok) {
      if (resp.status === 401) {
        window.localStorage.removeItem("meridix_access_token");
      }
      btn.textContent = "Wallet / Auth";
      btn.classList.remove("is-on");
      return;
    }
    const me = (await resp.json()) as Record<string, unknown>;
    const userObj = (me.user || {}) as Record<string, unknown>;
    const walletObj = (me.wallet || {}) as Record<string, unknown>;
    const email = String(me.email || userObj.email || "").trim();
    const wAddr = String(me.wallet_address || walletObj.user_main_address || "").trim();
    const shortEmail = email.includes("@") ? email.split("@")[0].slice(0, 10) : "Signed In";
    const shortWallet = wAddr.startsWith("0x") ? `${wAddr.slice(0, 6)}..${wAddr.slice(-4)}` : "Connect Wallet";
    btn.textContent = `${shortEmail} • ${shortWallet}`;
    btn.title = `Signed in as ${email || "MERIDIX User"} (${wAddr || "Wallet not linked yet"})`;
    btn.classList.add("is-on");
  } catch {
    /* keep default label */
  }
}

async function initTerminal(): Promise<void> {
  readInitialUrlState();
  const tfSel = document.getElementById("ctx-tf-select") as HTMLSelectElement | null;
  if (tfSel) tfSel.value = state.timeframe;

  updateWorldClocks();
  setInterval(updateWorldClocks, 1000);
  bindEvents();

  void runBootConsole();
  void hydrateAuthProfileBadge();
  await Promise.allSettled([refreshMarketOverview(), renderActiveModule(), refreshBackgroundStreams()]);

  void fetchJson("/api/v1/terminal/radar")
    .then((r) => {
      state.radarData = r;
      renderRightStream();
    })
    .catch(() => undefined);

  setInterval(() => {
    void refreshMarketOverview();
    if (state.activeModule === "CHART" && state.timeframe.endsWith("s")) {
      void refreshCandlesAndChart();
    }
  }, 6000);

  setInterval(() => {
    void refreshBackgroundStreams();
  }, 18000);
}

document.addEventListener("DOMContentLoaded", () => {
  void initTerminal();
});

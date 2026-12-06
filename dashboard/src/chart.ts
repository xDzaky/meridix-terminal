import type { ChartOverlayBar, RiskPlan, SMCStructure } from "./types.ts";

interface ThemeColors {
  bgCanvas: string;
  gridLine: string;
  inkMuted: string;
  inkPrimary: string;
  buy: string;
  buyBg: string;
  sell: string;
  sellBg: string;
  accentGold: string;
  accentBtc: string;
  emaSlow: string;
  fontMono: string;
}

function readThemeTokens(): ThemeColors {
  const style = getComputedStyle(document.documentElement);
  const token = (name: string): string => style.getPropertyValue(name).trim();
  return {
    bgCanvas: token("--bg-canvas"),
    gridLine: token("--border-subtle"),
    inkMuted: token("--ink-muted"),
    inkPrimary: token("--ink-primary"),
    buy: token("--signal-buy"),
    buyBg: token("--signal-buy-bg"),
    sell: token("--signal-sell"),
    sellBg: token("--signal-sell-bg"),
    accentGold: token("--accent-gold"),
    accentBtc: token("--accent-btc"),
    emaSlow: token("--ema-slow"),
    fontMono: token("--font-mono"),
  };
}

export function renderCandlestickChart(
  canvas: HTMLCanvasElement,
  bars: ChartOverlayBar[],
  riskPlan: RiskPlan | null,
  smc: SMCStructure | null = null,
): void {
  const ctx = canvas.getContext("2d");
  if (!ctx) return;

  const rect = canvas.getBoundingClientRect();
  const dpr = window.devicePixelRatio || 1;
  const width = Math.max(Math.floor(rect.width), 280);
  const height = Math.max(Math.floor(rect.height), 220);

  if (canvas.width !== Math.floor(width * dpr) || canvas.height !== Math.floor(height * dpr)) {
    canvas.width = Math.floor(width * dpr);
    canvas.height = Math.floor(height * dpr);
  }
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

  const colors = readThemeTokens();
  ctx.fillStyle = colors.bgCanvas;
  ctx.fillRect(0, 0, width, height);

  if (bars.length < 2) {
    ctx.fillStyle = colors.inkMuted;
    ctx.font = `12px ${colors.fontMono}`;
    ctx.fillText("Loading market bars...", 16, height / 2);
    return;
  }

  const visible = bars.slice(-76);
  const padLeft = 10;
  const padRight = 72;
  const padTop = 16;
  const padBottom = 26;
  const plotW = Math.max(width - padLeft - padRight, 60);
  const plotH = Math.max(height - padTop - padBottom, 80);

  let minPrice = Number.POSITIVE_INFINITY;
  let maxPrice = Number.NEGATIVE_INFINITY;

  for (const b of visible) {
    minPrice = Math.min(minPrice, b.low);
    maxPrice = Math.max(maxPrice, b.high);
    if (b.supertrend !== null) {
      minPrice = Math.min(minPrice, b.supertrend);
      maxPrice = Math.max(maxPrice, b.supertrend);
    }
    if (b.ema_200 !== null) {
      minPrice = Math.min(minPrice, b.ema_200);
      maxPrice = Math.max(maxPrice, b.ema_200);
    }
  }

  if (riskPlan !== null) {
    minPrice = Math.min(minPrice, riskPlan.stop_loss, riskPlan.take_profit_1, riskPlan.take_profit_2);
    maxPrice = Math.max(maxPrice, riskPlan.stop_loss, riskPlan.take_profit_1, riskPlan.take_profit_2);
  }

  const padRange = Math.max((maxPrice - minPrice) * 0.06, 0.5);
  minPrice -= padRange;
  maxPrice += padRange;

  const yOf = (price: number): number =>
    padTop + ((maxPrice - price) / Math.max(maxPrice - minPrice, 1e-6)) * plotH;
  const stepX = plotW / visible.length;
  const xOf = (idx: number): number => padLeft + (idx + 0.5) * stepX;

  // Horizontal price grid
  ctx.strokeStyle = colors.gridLine;
  ctx.lineWidth = 1;
  ctx.font = `11px ${colors.fontMono}`;
  ctx.fillStyle = colors.inkMuted;

  const gridTicks = 5;
  for (let g = 0; g <= gridTicks; g++) {
    const ratio = g / gridTicks;
    const y = padTop + ratio * plotH;
    const priceVal = maxPrice - ratio * (maxPrice - minPrice);
    ctx.beginPath();
    ctx.moveTo(padLeft, y);
    ctx.lineTo(padLeft + plotW, y);
    ctx.stroke();
    ctx.fillText(priceVal.toFixed(2), padLeft + plotW + 6, y + 4);
  }

  // Candlesticks
  const bodyW = Math.max(Math.min(stepX * 0.66, 9), 2);
  for (let i = 0; i < visible.length; i++) {
    const b = visible[i];
    const x = xOf(i);
    const isBull = b.close >= b.open;
    const col = isBull ? colors.buy : colors.sell;

    ctx.strokeStyle = col;
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(x, yOf(b.high));
    ctx.lineTo(x, yOf(b.low));
    ctx.stroke();

    const yTop = yOf(Math.max(b.open, b.close));
    const yBot = yOf(Math.min(b.open, b.close));
    ctx.fillStyle = col;
    ctx.fillRect(x - bodyW / 2, yTop, bodyW, Math.max(yBot - yTop, 1.5));
  }

  // Overlay polylines helper
  const drawOverlay = (
    getter: (bar: ChartOverlayBar) => number | null,
    color: string,
    lineWidth = 1.5,
  ): void => {
    ctx.strokeStyle = color;
    ctx.lineWidth = lineWidth;
    ctx.beginPath();
    let started = false;
    for (let i = 0; i < visible.length; i++) {
      const val = getter(visible[i]);
      if (val === null) {
        started = false;
        continue;
      }
      const x = xOf(i);
      const y = yOf(val);
      if (!started) {
        ctx.moveTo(x, y);
        started = true;
      } else {
        ctx.lineTo(x, y);
      }
    }
    ctx.stroke();
  };

  drawOverlay((b) => b.vwap, colors.accentGold, 1.25);
  drawOverlay((b) => b.ema_50, colors.accentBtc, 1.5);
  drawOverlay((b) => b.ema_200, colors.emaSlow, 1.5);

  // SuperTrend(10,3) directional segments
  for (let i = 1; i < visible.length; i++) {
    const prev = visible[i - 1];
    const curr = visible[i];
    if (prev.supertrend === null || curr.supertrend === null || prev.supertrend_dir !== curr.supertrend_dir) {
      continue;
    }
    ctx.strokeStyle = curr.supertrend_dir >= 0 ? colors.buy : colors.sell;
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.moveTo(xOf(i - 1), yOf(prev.supertrend));
    ctx.lineTo(xOf(i), yOf(curr.supertrend));
    ctx.stroke();
  }

  // ATR Risk Plan horizontal execution lines (SL, TP1, TP2)
  if (riskPlan !== null) {
    const drawLevel = (price: number, label: string, color: string): void => {
      const y = yOf(price);
      if (y < padTop || y > padTop + plotH) return;
      ctx.save();
      ctx.setLineDash([4, 4]);
      ctx.strokeStyle = color;
      ctx.lineWidth = 1.2;
      ctx.beginPath();
      ctx.moveTo(padLeft, y);
      ctx.lineTo(padLeft + plotW, y);
      ctx.stroke();
      ctx.restore();

      ctx.fillStyle = color;
      ctx.font = `10px ${colors.fontMono}`;
      ctx.fillText(`${label} ${price.toFixed(2)}`, padLeft + 6, y - 4);
    };

    drawLevel(riskPlan.stop_loss, "SL", colors.sell);
    drawLevel(riskPlan.take_profit_1, "TP1", colors.buy);
    drawLevel(riskPlan.take_profit_2, "TP2", colors.buy);
  }

  // Smart Money Concepts (SMC) Order Block Zone & BOS/CHoCH tag
  if (smc !== null) {
    if (smc.nearest_ob_zone) {
      const [obLow, obHigh] = smc.nearest_ob_zone;
      const yTop = Math.max(yOf(obHigh), padTop);
      const yBot = Math.min(yOf(obLow), padTop + plotH);
      if (yBot > yTop) {
        ctx.fillStyle = smc.bias === "BEARISH" ? colors.sellBg : colors.buyBg;
        ctx.fillRect(padLeft, yTop, plotW, yBot - yTop);
        ctx.fillStyle = smc.bias === "BEARISH" ? colors.sell : colors.buy;
        ctx.font = `10px ${colors.fontMono}`;
        ctx.fillText(
          `SMC OB [${obLow.toFixed(2)} - ${obHigh.toFixed(2)}]`,
          padLeft + plotW - 188,
          yTop + 11,
        );
      }
    }
    if (smc.last_event) {
      ctx.fillStyle = smc.bias === "BEARISH" ? colors.sell : colors.buy;
      ctx.font = `10px ${colors.fontMono}`;
      ctx.fillText(`SMC: ${smc.last_event}`, padLeft + 6, padTop + 12);
    }
  }

  // X-axis UTC timestamps
  ctx.fillStyle = colors.inkMuted;
  ctx.font = `10px ${colors.fontMono}`;
  const xStepIndices = [0, Math.floor(visible.length / 2), visible.length - 1];
  for (const idx of xStepIndices) {
    const bar = visible[idx];
    if (!bar) continue;
    const label = bar.timestamp_utc.slice(5, 16).replace("T", " ");
    const xPos = Math.min(Math.max(xOf(idx) - 28, padLeft), padLeft + plotW - 64);
    ctx.fillText(label, xPos, height - 8);
  }
}

export interface ChartAnnotationZone {
  id?: string;
  kind: string;
  label: string;
  side: string;
  direction?: string;
  status?: string;
  t_start: number;
  t_end: number;
  low: number;
  high: number;
}

export interface ChartAnnotationLine {
  id?: string;
  kind: string;
  label: string;
  status?: string;
  t_start: number;
  t_end: number;
  price: number;
}

export interface ChartAnnotationPosition {
  side: string;
  t_start: number;
  t_end: number;
  entry: number;
  sl: number;
  tp: number;
  label: string;
  reason: string;
}

export interface ChartAnnotationsPayload {
  zones: ChartAnnotationZone[];
  lines: ChartAnnotationLine[];
  positions: ChartAnnotationPosition[];
}

export type DrawingToolMode = "cursor" | "trendline" | "hline" | "box";

interface UserDrawing {
  kind: "trendline" | "hline" | "box";
  t1: number;
  p1: number;
  t2: number;
  p2: number;
}

interface LightweightChartsSeries {
  setData: (data: unknown[]) => void;
  update?: (data: unknown) => void;
  applyOptions: (opts: Record<string, unknown>) => void;
  createPriceLine: (opts: Record<string, unknown>) => unknown;
  removePriceLine: (line: unknown) => void;
  priceToCoordinate: (price: number) => number | null;
  coordinateToPrice: (coord: number) => number | null;
}

interface LightweightChartsGlobal {
  createChart: (
    container: HTMLElement,
    options: Record<string, unknown>,
  ) => {
    addSeries: (seriesType: unknown, options?: Record<string, unknown>) => LightweightChartsSeries;
    timeScale: () => {
      fitContent: () => void;
      scrollToRealTime: () => void;
      setVisibleLogicalRange: (range: { from: number; to: number }) => void;
      timeToCoordinate: (time: number) => number | null;
      coordinateToTime: (x: number) => number | null;
      subscribeVisibleLogicalRangeChange: (cb: () => void) => void;
    };
    applyOptions: (opts: Record<string, unknown>) => void;
    priceScale: (id: string) => { applyOptions: (opts: Record<string, unknown>) => void };
    takeScreenshot?: () => HTMLCanvasElement;
    remove: () => void;
  };
  CandlestickSeries: unknown;
  LineSeries: unknown;
  HistogramSeries: unknown;
}

let tvChartInstance: ReturnType<LightweightChartsGlobal["createChart"]> | null = null;
let tvCandleSeries: LightweightChartsSeries | null = null;
let tvVolumeSeries: LightweightChartsSeries | null = null;
let tvEma50Series: LightweightChartsSeries | null = null;
let tvEma200Series: LightweightChartsSeries | null = null;
let tvVwapSeries: LightweightChartsSeries | null = null;
let tvVwapUpSeries: LightweightChartsSeries | null = null;
let tvVwapLoSeries: LightweightChartsSeries | null = null;
let tvBbUpperSeries: LightweightChartsSeries | null = null;
let tvBbLowerSeries: LightweightChartsSeries | null = null;
let tvReplayLocked = false;
let tvReplayHudText = "";
let tvPriceLines: unknown[] = [];
let tvLastDatasetKey = "";
let tvCurrentAnnotations: ChartAnnotationsPayload = { zones: [], lines: [], positions: [] };
let tvSortedTimes: number[] = [];
let tvBarsCache: Array<{ time: number; open: number; high: number; low: number; close: number; volume: number }> = [];
let tvAutoDrawEnabled = false;
let tvToolMode: DrawingToolMode = "cursor";
let tvUserDrawings: UserDrawing[] = [];
let tvDraftDrawing: UserDrawing | null = null;
let tvOverlayCanvas: HTMLCanvasElement | null = null;
let tvSelectedPositionTime: number | null = null;
const tvIndicatorFlags = { ema50: true, ema200: true, vwap: false, bb: false, vp: true };

function nearestTimeCoord(targetSec: number): number | null {
  if (!tvChartInstance || tvSortedTimes.length < 2) return null;
  const ts = tvChartInstance.timeScale();
  const direct = ts.timeToCoordinate(targetSec);
  if (direct !== null) return direct;

  // Find two visible bars to extrapolate exact off-screen x-coordinate (prevents left-edge pileup & scroll drift!)
  let idxA = -1;
  let xA = 0;
  let idxB = -1;
  let xB = 0;
  for (let k = tvSortedTimes.length - 1; k >= 0; k--) {
    const cx = ts.timeToCoordinate(tvSortedTimes[k]);
    if (cx !== null) {
      if (idxB === -1) {
        idxB = k;
        xB = cx;
      } else if (idxB - k >= 2) {
        idxA = k;
        xA = cx;
        break;
      }
    }
  }
  if (idxA === -1 || idxB === -1) return null;
  const dt = Math.max(60, tvSortedTimes[idxB] - tvSortedTimes[idxA]);
  const pxPerSec = (xB - xA) / dt;
  return xB + (targetSec - tvSortedTimes[idxB]) * pxPerSec;
}

function redrawTradingViewOverlay(): void {
  if (!tvOverlayCanvas || !tvChartInstance || !tvCandleSeries) return;
  const ctx = tvOverlayCanvas.getContext("2d");
  if (!ctx) return;

  const rect = tvOverlayCanvas.getBoundingClientRect();
  const dpr = window.devicePixelRatio || 1;
  const w = Math.max(Math.floor(rect.width), 100);
  const h = Math.max(Math.floor(rect.height), 100);
  if (tvOverlayCanvas.width !== Math.floor(w * dpr) || tvOverlayCanvas.height !== Math.floor(h * dpr)) {
    tvOverlayCanvas.width = Math.floor(w * dpr);
    tvOverlayCanvas.height = Math.floor(h * dpr);
  }
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, w, h);

  const colors = readThemeTokens();
  const plotRight = w - 68; // Keep right price axis clean
  ctx.save();
  ctx.beginPath();
  ctx.rect(0, 0, plotRight, h - 24);
  ctx.clip();

  if (tvIndicatorFlags.vp && tvBarsCache.length > 10) {
    // Left-Axis Volume Profile (VPVR) Buy/Sell Histogram (like Image 3!)
    const visBars = tvBarsCache.filter((b) => {
      const cx = nearestTimeCoord(b.time);
      return cx !== null && cx >= 0 && cx <= plotRight;
    });
    if (visBars.length >= 6) {
      let pMin = Number.POSITIVE_INFINITY;
      let pMax = Number.NEGATIVE_INFINITY;
      for (const b of visBars) {
        pMin = Math.min(pMin, b.low);
        pMax = Math.max(pMax, b.high);
      }
      if (pMax > pMin) {
        const bins = 24;
        const buyVol = new Array<number>(bins).fill(0);
        const sellVol = new Array<number>(bins).fill(0);
        for (const b of visBars) {
          const mid = (b.high + b.low + b.close) / 3;
          const bi = Math.min(bins - 1, Math.max(0, Math.floor(((mid - pMin) / (pMax - pMin)) * bins)));
          const v = Math.max(b.volume, 1);
          if (b.close >= b.open) buyVol[bi] += v;
          else sellVol[bi] += v;
        }
        const maxV = Math.max(...buyVol.map((v, idx) => v + sellVol[idx]), 1);
        const maxBarW = Math.min(82, plotRight * 0.14);
        const stepP = (pMax - pMin) / bins;
        for (let bi = 0; bi < bins; bi++) {
          const yTop = tvCandleSeries.priceToCoordinate(pMin + (bi + 1) * stepP);
          const yBot = tvCandleSeries.priceToCoordinate(pMin + bi * stepP);
          if (yTop === null || yBot === null) continue;
          const bh = Math.max(Math.abs(yBot - yTop) - 1, 2);
          const bwBuy = (buyVol[bi] / maxV) * maxBarW;
          const bwSell = (sellVol[bi] / maxV) * maxBarW;
          ctx.globalAlpha = 0.28;
          ctx.fillStyle = colors.accentBtc;
          ctx.fillRect(0, Math.min(yTop, yBot), bwBuy, bh);
          ctx.fillStyle = colors.sell;
          ctx.fillRect(bwBuy, Math.min(yTop, yBot), bwSell, bh);
        }
      }
    }
  }

  if (tvAutoDrawEnabled) {
    // Anti-collision label tracker: shifts colliding labels vertically by +/-16px
    const placedLabels: Array<{ x: number; y: number }> = [];
    const resolveLabelY = (x: number, rawY: number, preferUp = true): number => {
      let y = Math.max(14, Math.min(h - 28, rawY));
      for (let attempt = 0; attempt < 5; attempt++) {
        const hit = placedLabels.some((pt) => Math.abs(pt.x - x) < 40 && Math.abs(pt.y - y) < 16);
        if (!hit) break;
        const step = (attempt + 1) * 16;
        y = preferUp ? rawY - step : rawY + step;
        if (y < 14) y = rawY + step;
        if (y > h - 28) y = rawY - step;
      }
      placedLabels.push({ x, y });
      return y;
    };

    // 1. Shaded SMC Zones: BULL OB (buy token), BEAR OB (sell token), Mitigated (0.06 opacity), POC
    for (const z of tvCurrentAnnotations.zones) {
      if (z.status === "INVALIDATED") continue;
      const x1 = nearestTimeCoord(z.t_start);
      const x2 = nearestTimeCoord(z.t_end);
      const yTop = tvCandleSeries.priceToCoordinate(z.high);
      const yBot = tvCandleSeries.priceToCoordinate(z.low);
      if (x1 === null || x2 === null || yTop === null || yBot === null) continue;
      const boxX = Math.min(x1, x2);
      const boxW = Math.max(Math.abs(x2 - x1), 24);
      const boxY = Math.min(yTop, yBot);
      const boxH = Math.max(Math.abs(yBot - yTop), 10);

      const isBullOb = z.kind === "BULL_OB" || z.direction === "BULLISH" || z.side === "LONG";
      const isBearOb = z.kind === "BEAR_OB" || z.direction === "BEARISH" || z.side === "SHORT";
      const isMitigated = z.status === "MITIGATED";
      const strokeCol =
        z.kind === "POC"
          ? colors.accentGold
          : isBullOb
            ? colors.buy
            : isBearOb
              ? colors.sell
              : colors.accentBtc;
      ctx.globalAlpha = isMitigated ? 0.06 : z.kind === "POC" ? 0.14 : 0.14;
      ctx.fillStyle = strokeCol;
      ctx.fillRect(boxX, boxY, boxW, boxH);
      ctx.globalAlpha = isMitigated ? 0.35 : 0.85;
      ctx.strokeStyle = strokeCol;
      ctx.lineWidth = 1;
      ctx.strokeRect(boxX, boxY, boxW, boxH);

      ctx.globalAlpha = isMitigated ? 0.55 : 0.95;
      ctx.fillStyle = strokeCol;
      ctx.font = `600 10px ${colors.fontMono}`;
      const lblY = resolveLabelY(boxX + 5, boxY + Math.min(boxH - 2, 12), false);
      ctx.fillText(isMitigated ? `${z.label} (MIT)` : z.label, boxX + 5, lblY);
    }

    // 2. Structure & Liquidity Lines: BOS, CHoCH, BSL/SSL (Resting vs SWEPT), HTF S/R & S/R FLIP
    for (const ln of tvCurrentAnnotations.lines) {
      const x1 = nearestTimeCoord(ln.t_start);
      const x2 = nearestTimeCoord(ln.t_end);
      const y = tvCandleSeries.priceToCoordinate(ln.price);
      if (x1 === null || x2 === null || y === null) continue;

      const isSwept = ln.status === "SWEPT" || ln.label.includes("SWEPT");
      const isChoch = ln.kind.includes("CHoCH");
      const isBullBos = ln.kind === "BULLISH_BOS";
      const isBearBos = ln.kind === "BEARISH_BOS";
      const isSr = ln.kind === "HTF_SUPPORT" || ln.kind === "HTF_RESISTANCE" || ln.kind === "SR_FLIP";

      const lineCol = isBullBos
        ? colors.buy
        : isBearBos
          ? colors.sell
          : isChoch
            ? colors.accentGold
            : isSr
              ? ln.kind === "SR_FLIP"
                ? colors.accentGold
                : colors.accentBtc
              : isSwept
                ? colors.accentGold
                : colors.inkPrimary;

      ctx.globalAlpha = isSwept ? 0.72 : 0.85;
      ctx.strokeStyle = lineCol;
      ctx.lineWidth = isSr ? 1.25 : 1;
      ctx.setLineDash(isSwept || isChoch || isBullBos || isBearBos ? [4, 3] : isSr ? [6, 4] : []);
      ctx.beginPath();
      ctx.moveTo(x1, y);
      ctx.lineTo(x2, y);
      ctx.stroke();
      ctx.setLineDash([]);

      const midX = (x1 + x2) / 2;
      const lblY = resolveLabelY(midX, y - 4, true);
      const txtW = Math.max(36, ln.label.length * 6.2 + 8);
      ctx.fillStyle = colors.bgCanvas;
      ctx.globalAlpha = 0.85;
      ctx.fillRect(midX - txtW / 2, lblY - 10, txtW, 12);
      ctx.globalAlpha = 0.96;
      ctx.fillStyle = lineCol;
      ctx.font = `600 9px ${colors.fontMono}`;
      ctx.textAlign = "center";
      ctx.fillText(ln.label, midX, lblY);
      ctx.textAlign = "left";
    }

    // 3. Draw compact entry markers for ALL visible historical setups + full R:R box for selected/latest!
    const posList = tvCurrentAnnotations.positions;
    const activePos =
      posList.find((p) => tvSelectedPositionTime !== null && p.t_start === tvSelectedPositionTime) ??
      (posList.length > 0 ? posList[posList.length - 1] : null);

    for (const p of posList) {
      const px = nearestTimeCoord(p.t_start);
      const py = tvCandleSeries.priceToCoordinate(p.entry);
      if (px === null || py === null || px < 0 || px > plotRight) continue;
      const col = p.side === "LONG" ? colors.buy : colors.sell;
      ctx.globalAlpha = 0.92;
      ctx.fillStyle = col;
      ctx.beginPath();
      ctx.arc(px, py, 4, 0, Math.PI * 2);
      ctx.fill();
      ctx.font = `700 9px ${colors.fontMono}`;
      const lblY = resolveLabelY(px + 6, py + (p.side === "LONG" ? 12 : -8), p.side !== "LONG");
      ctx.fillText(p.label, px + 6, lblY);
    }

    if (activePos) {
      const x1 = nearestTimeCoord(activePos.t_start);
      const x2 = nearestTimeCoord(activePos.t_end);
      const yEnt = tvCandleSeries.priceToCoordinate(activePos.entry);
      const yTp = tvCandleSeries.priceToCoordinate(activePos.tp);
      const ySl = tvCandleSeries.priceToCoordinate(activePos.sl);
      if (x1 !== null && x2 !== null && yEnt !== null && yTp !== null && ySl !== null) {
        const boxW = Math.max(Math.abs(x2 - x1), 42);
        ctx.globalAlpha = 0.22;
        ctx.fillStyle = colors.buy;
        ctx.fillRect(x1, Math.min(yEnt, yTp), boxW, Math.abs(yTp - yEnt));
        ctx.fillStyle = colors.sell;
        ctx.fillRect(x1, Math.min(yEnt, ySl), boxW, Math.abs(ySl - yEnt));

        ctx.globalAlpha = 0.9;
        ctx.strokeStyle = colors.inkPrimary;
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(x1, yEnt);
        ctx.lineTo(x1 + boxW, yEnt);
        ctx.stroke();

        const ax2 = x1 + boxW - 6;
        const ay2 = yTp + (activePos.side === "LONG" ? 8 : -8);
        ctx.strokeStyle = colors.inkPrimary;
        ctx.lineWidth = 1.5;
        ctx.beginPath();
        ctx.moveTo(x1 + 4, yEnt);
        ctx.lineTo(ax2, ay2);
        ctx.stroke();

        ctx.fillStyle = activePos.side === "LONG" ? colors.buy : colors.sell;
        ctx.font = `700 10px ${colors.fontMono}`;
        ctx.fillText(activePos.label, x1 + 4, Math.min(yEnt, yTp) - 5);
      }
    }
  }

  // On-chart Replay Live Analysis Banner (visible during live browser playback & video recording)
  if (tvReplayLocked && tvReplayHudText) {
    ctx.globalAlpha = 0.88;
    ctx.fillStyle = colors.bgCanvas;
    ctx.fillRect(10, 10, Math.min(plotRight - 20, 620), 28);
    ctx.strokeStyle = colors.buy;
    ctx.lineWidth = 1;
    ctx.strokeRect(10, 10, Math.min(plotRight - 20, 620), 28);
    ctx.globalAlpha = 0.98;
    ctx.fillStyle = colors.inkPrimary;
    ctx.font = `600 11px ${colors.fontMono}`;
    ctx.fillText(tvReplayHudText.slice(0, 92), 18, 28);
  }

  // 4. User Manual Drawings (Trendline / H-Line / Zone Box)
  const allDrawings = tvDraftDrawing ? [...tvUserDrawings, tvDraftDrawing] : tvUserDrawings;
  for (const d of allDrawings) {
    const x1 = nearestTimeCoord(d.t1);
    const x2 = nearestTimeCoord(d.t2);
    const y1 = tvCandleSeries.priceToCoordinate(d.p1);
    const y2 = tvCandleSeries.priceToCoordinate(d.p2);
    if (y1 === null) continue;

    ctx.globalAlpha = 0.92;
    ctx.strokeStyle = colors.accentGold;
    ctx.lineWidth = 1.6;
    if (d.kind === "hline") {
      ctx.beginPath();
      ctx.moveTo(0, y1);
      ctx.lineTo(plotRight, y1);
      ctx.stroke();
      ctx.fillStyle = colors.accentGold;
      ctx.font = `600 10px ${colors.fontMono}`;
      ctx.fillText(`H-LINE ${d.p1.toFixed(2)}`, 8, y1 - 4);
    } else if (x1 !== null && x2 !== null && y2 !== null) {
      if (d.kind === "trendline") {
        ctx.beginPath();
        ctx.moveTo(x1, y1);
        ctx.lineTo(x2, y2);
        ctx.stroke();
      } else if (d.kind === "box") {
        ctx.globalAlpha = 0.2;
        ctx.fillStyle = colors.accentGold;
        ctx.fillRect(Math.min(x1, x2), Math.min(y1, y2), Math.abs(x2 - x1), Math.abs(y2 - y1));
        ctx.globalAlpha = 0.9;
        ctx.strokeRect(Math.min(x1, x2), Math.min(y1, y2), Math.abs(x2 - x1), Math.abs(y2 - y1));
      }
    }
  }

  ctx.restore();
  ctx.globalAlpha = 1.0;
}

function attachOverlayDrawingListeners(overlay: HTMLCanvasElement): void {
  overlay.addEventListener("pointerdown", (ev) => {
    if (tvToolMode === "cursor" || !tvChartInstance || !tvCandleSeries) return;
    const rect = overlay.getBoundingClientRect();
    const x = ev.clientX - rect.left;
    const y = ev.clientY - rect.top;
    const t = tvChartInstance.timeScale().coordinateToTime(x) ?? tvSortedTimes[tvSortedTimes.length - 1] ?? 0;
    const p = tvCandleSeries.coordinateToPrice(y);
    if (p === null) return;
    if (tvToolMode === "hline") {
      tvUserDrawings.push({ kind: "hline", t1: t, p1: p, t2: t, p2: p });
      redrawTradingViewOverlay();
      return;
    }
    tvDraftDrawing = { kind: tvToolMode, t1: t, p1: p, t2: t, p2: p };
    redrawTradingViewOverlay();
  });

  overlay.addEventListener("pointermove", (ev) => {
    if (!tvDraftDrawing || !tvChartInstance || !tvCandleSeries) return;
    const rect = overlay.getBoundingClientRect();
    const x = ev.clientX - rect.left;
    const y = ev.clientY - rect.top;
    const t = tvChartInstance.timeScale().coordinateToTime(x) ?? tvDraftDrawing.t2;
    const p = tvCandleSeries.coordinateToPrice(y);
    if (p === null) return;
    tvDraftDrawing.t2 = t;
    tvDraftDrawing.p2 = p;
    redrawTradingViewOverlay();
  });

  overlay.addEventListener("pointerup", () => {
    if (!tvDraftDrawing) return;
    tvUserDrawings.push(tvDraftDrawing);
    tvDraftDrawing = null;
    redrawTradingViewOverlay();
  });
}

export function setTradingViewTool(mode: DrawingToolMode): void {
  tvToolMode = mode;
  if (tvOverlayCanvas) {
    tvOverlayCanvas.style.pointerEvents = mode === "cursor" ? "none" : "auto";
    tvOverlayCanvas.style.cursor = mode === "cursor" ? "default" : "crosshair";
  }
}

export function setTradingViewAutoDraw(enabled: boolean): void {
  tvAutoDrawEnabled = enabled;
  redrawTradingViewOverlay();
}

export function clearTradingViewDrawings(): void {
  tvUserDrawings = [];
  tvDraftDrawing = null;
  redrawTradingViewOverlay();
}

export function toggleTradingViewIndicator(key: "ema50" | "ema200" | "vwap" | "bb" | "vp", visible: boolean): void {
  tvIndicatorFlags[key] = visible;
  if (key === "ema50") tvEma50Series?.applyOptions({ visible });
  if (key === "ema200") tvEma200Series?.applyOptions({ visible });
  if (key === "vwap") {
    tvVwapSeries?.applyOptions({ visible });
    tvVwapUpSeries?.applyOptions({ visible });
    tvVwapLoSeries?.applyOptions({ visible });
  }
  if (key === "bb") {
    tvBbUpperSeries?.applyOptions({ visible });
    tvBbLowerSeries?.applyOptions({ visible });
  }
  if (key === "vp") {
    tvVolumeSeries?.applyOptions({ visible });
    redrawTradingViewOverlay();
  }
}

export function jumpTradingViewToTime(unixSec: number): void {
  tvSelectedPositionTime = unixSec;
  if (!tvChartInstance || tvSortedTimes.length === 0) return;
  let idx = tvSortedTimes.findIndex((t) => t >= unixSec);
  if (idx < 0) idx = tvSortedTimes.length - 1;
  tvChartInstance.timeScale().setVisibleLogicalRange({
    from: Math.max(0, idx - 35),
    to: Math.min(tvSortedTimes.length + 6, idx + 35),
  });
  requestAnimationFrame(() => redrawTradingViewOverlay());
}

export function resetTradingViewZoom(): void {
  if (tvChartInstance) {
    tvChartInstance.timeScale().scrollToRealTime();
    requestAnimationFrame(() => redrawTradingViewOverlay());
  }
}

export function resizeTradingViewChart(width: number, height: number): void {
  if (!tvChartInstance) return;
  tvChartInstance.applyOptions({ width: Math.max(280, Math.floor(width)), height: Math.max(260, Math.floor(height)) });
  requestAnimationFrame(() => redrawTradingViewOverlay());
}

export function setTradingViewReplayLock(locked: boolean): void {
  tvReplayLocked = locked;
  if (!locked) {
    tvReplayHudText = "";
  }
}

export function getTradingViewReplayContext(): {
  chart: ReturnType<LightweightChartsGlobal["createChart"]> | null;
  candleSeries: LightweightChartsSeries | null;
  overlayCanvas: HTMLCanvasElement | null;
  setReplayBars: (
    bars: Array<{ time: number; open: number; high: number; low: number; close: number; volume: number }>,
    ema50: Array<{ time: number; value: number }>,
    ema200: Array<{ time: number; value: number }>,
  ) => void;
  updateReplayBar: (
    bar: { time: number; open: number; high: number; low: number; close: number; volume: number },
    ema50Pt?: { time: number; value: number },
    ema200Pt?: { time: number; value: number },
  ) => void;
  setReplayAnnotations: (ann: ChartAnnotationsPayload, times: number[], hudText?: string) => void;
} {
  return {
    chart: tvChartInstance,
    candleSeries: tvCandleSeries,
    overlayCanvas: tvOverlayCanvas,
    setReplayBars: (bars, ema50, ema200) => {
      tvBarsCache = bars;
      tvSortedTimes = bars.map((b) => b.time);
      tvCandleSeries?.setData(bars.map((b) => ({ time: b.time, open: b.open, high: b.high, low: b.low, close: b.close })));
      tvEma50Series?.setData(ema50);
      tvEma200Series?.setData(ema200);
      tvVwapSeries?.setData([]);
      tvVwapUpSeries?.setData([]);
      tvVwapLoSeries?.setData([]);
      tvBbUpperSeries?.setData([]);
      tvBbLowerSeries?.setData([]);
      tvVolumeSeries?.setData(
        bars.map((b) => ({
          time: b.time,
          value: b.volume,
          color: b.close >= b.open ? "rgba(0,229,153,0.28)" : "rgba(255,77,106,0.28)",
        })),
      );
      tvChartInstance?.priceScale("right").applyOptions({ autoScale: true });
    },
    updateReplayBar: (bar, ema50Pt, ema200Pt) => {
      tvBarsCache.push(bar);
      tvSortedTimes.push(bar.time);
      tvCandleSeries?.update?.({ time: bar.time, open: bar.open, high: bar.high, low: bar.low, close: bar.close });
      if (ema50Pt) tvEma50Series?.update?.(ema50Pt);
      if (ema200Pt) tvEma200Series?.update?.(ema200Pt);
      tvVolumeSeries?.update?.({
        time: bar.time,
        value: bar.volume,
        color: bar.close >= bar.open ? "rgba(0,229,153,0.28)" : "rgba(255,77,106,0.28)",
      });
      tvChartInstance?.priceScale("right").applyOptions({ autoScale: true });
    },
    setReplayAnnotations: (ann: ChartAnnotationsPayload, times: number[], hudText = "") => {
      tvCurrentAnnotations = ann;
      tvSortedTimes = times;
      tvAutoDrawEnabled = true;
      tvReplayHudText = hudText;
      tvChartInstance?.priceScale("right").applyOptions({ autoScale: true });
      redrawTradingViewOverlay();
    },
  };
}

export function renderTradingViewChart(
  container: HTMLElement,
  bars: ChartOverlayBar[],
  riskPlan: RiskPlan | null,
  datasetKey = "",
  annotations: ChartAnnotationsPayload | null = null,
): boolean {
  if (tvReplayLocked) {
    return true;
  }
  const lwc = (window as unknown as { LightweightCharts?: LightweightChartsGlobal }).LightweightCharts;
  if (!lwc || typeof lwc.createChart !== "function" || bars.length < 2) {
    return false;
  }

  const colors = readThemeTokens();
  const rect = container.getBoundingClientRect();
  const width = Math.max(Math.floor(rect.width), 280);
  const height = Math.max(Math.floor(rect.height), 300);

  if (!tvChartInstance) {
    container.replaceChildren();
    tvChartInstance = lwc.createChart(container, {
      width,
      height,
      layout: {
        background: { color: colors.bgCanvas },
        textColor: colors.inkMuted,
        fontFamily: colors.fontMono,
      },
      grid: {
        vertLines: { color: colors.gridLine },
        horzLines: { color: colors.gridLine },
      },
      crosshair: { mode: 0 },
      rightPriceScale: {
        borderColor: colors.gridLine,
        scaleMargins: { top: 0.06, bottom: 0.22 },
      },
      timeScale: {
        borderColor: colors.gridLine,
        timeVisible: true,
        secondsVisible: false,
      },
      handleScroll: {
        mouseWheel: true,
        pressedMouseMove: true,
        horzTouchDrag: true,
        vertTouchDrag: false,
      },
      handleScale: {
        axisPressedMouseMove: true,
        mouseWheel: true,
        pinch: true,
      },
    });
    tvCandleSeries = tvChartInstance.addSeries(lwc.CandlestickSeries, {
      upColor: colors.buy,
      downColor: colors.sell,
      borderUpColor: colors.buy,
      borderDownColor: colors.sell,
      wickUpColor: colors.buy,
      wickDownColor: colors.sell,
    });
    tvEma50Series = tvChartInstance.addSeries(lwc.LineSeries, {
      color: colors.accentBtc,
      lineWidth: 1,
      priceLineVisible: false,
      lastValueVisible: false,
      visible: tvIndicatorFlags.ema50,
    });
    tvEma200Series = tvChartInstance.addSeries(lwc.LineSeries, {
      color: colors.emaSlow,
      lineWidth: 2,
      priceLineVisible: false,
      lastValueVisible: false,
      visible: tvIndicatorFlags.ema200,
    });
    if (lwc.HistogramSeries) {
      tvVolumeSeries = tvChartInstance.addSeries(lwc.HistogramSeries, {
        priceFormat: { type: "volume" },
        priceScaleId: "vol",
        priceLineVisible: false,
        lastValueVisible: false,
        visible: tvIndicatorFlags.vp,
      });
      tvChartInstance.priceScale("vol").applyOptions({
        scaleMargins: { top: 0.84, bottom: 0.01 },
        visible: false,
      });
    }
    tvVwapSeries = tvChartInstance.addSeries(lwc.LineSeries, {
      color: colors.accentGold,
      lineWidth: 1,
      lineStyle: 2,
      priceLineVisible: false,
      lastValueVisible: false,
      visible: tvIndicatorFlags.vwap,
    });
    tvVwapUpSeries = tvChartInstance.addSeries(lwc.LineSeries, {
      color: colors.buy,
      lineWidth: 1,
      lineStyle: 2,
      priceLineVisible: false,
      lastValueVisible: false,
      visible: tvIndicatorFlags.vwap,
    });
    tvVwapLoSeries = tvChartInstance.addSeries(lwc.LineSeries, {
      color: colors.buy,
      lineWidth: 1,
      lineStyle: 2,
      priceLineVisible: false,
      lastValueVisible: false,
      visible: tvIndicatorFlags.vwap,
    });
    tvBbUpperSeries = tvChartInstance.addSeries(lwc.LineSeries, {
      color: colors.inkMuted,
      lineWidth: 1,
      lineStyle: 3,
      priceLineVisible: false,
      lastValueVisible: false,
      visible: tvIndicatorFlags.bb,
    });
    tvBbLowerSeries = tvChartInstance.addSeries(lwc.LineSeries, {
      color: colors.inkMuted,
      lineWidth: 1,
      lineStyle: 3,
      priceLineVisible: false,
      lastValueVisible: false,
      visible: tvIndicatorFlags.bb,
    });

    // Mount synchronized overlay canvas for auto-drawn ICT/OB/BB/FVG/BSL/SSL/R:R & manual drawings
    tvOverlayCanvas = document.createElement("canvas");
    tvOverlayCanvas.className = "tv-overlay-canvas";
    tvOverlayCanvas.style.pointerEvents = tvToolMode === "cursor" ? "none" : "auto";
    container.appendChild(tvOverlayCanvas);
    attachOverlayDrawingListeners(tvOverlayCanvas);

    tvChartInstance.timeScale().subscribeVisibleLogicalRangeChange(() => {
      redrawTradingViewOverlay();
    });
  } else {
    tvChartInstance.applyOptions({ width, height });
  }

  // Deduplicate and strictly sort by ascending UTC unix timestamp
  type RichBar = ChartOverlayBar & { volume?: number; bb_upper?: number | null; bb_lower?: number | null; vwap_upper?: number | null; vwap_lower?: number | null };
  const byTime = new Map<number, RichBar>();
  for (const b of bars) {
    const ms = Date.parse(b.timestamp_utc);
    if (!Number.isFinite(ms)) continue;
    const sec = Math.floor(ms / 1000);
    byTime.set(sec, b as RichBar);
  }
  const sortedTimes = Array.from(byTime.keys()).sort((a, b) => a - b);
  if (sortedTimes.length < 2 || !tvCandleSeries) return false;
  tvSortedTimes = sortedTimes;
  if (annotations) {
    tvCurrentAnnotations = annotations;
  }

  tvBarsCache = sortedTimes.map((t) => {
    const b = byTime.get(t)!;
    return { time: t, open: b.open, high: b.high, low: b.low, close: b.close, volume: Number(b.volume ?? 1) };
  });
  const candles = tvBarsCache.map((b) => ({ time: b.time, open: b.open, high: b.high, low: b.low, close: b.close }));
  const volData = tvBarsCache.map((b) => ({
    time: b.time,
    value: Math.max(b.volume, 0.1),
    color: b.close >= b.open ? colors.buyBg : colors.sellBg,
  }));
  const ema50Data = sortedTimes
    .filter((t) => byTime.get(t)!.ema_50 !== null)
    .map((t) => ({ time: t, value: byTime.get(t)!.ema_50 as number }));
  const ema200Data = sortedTimes
    .filter((t) => byTime.get(t)!.ema_200 !== null)
    .map((t) => ({ time: t, value: byTime.get(t)!.ema_200 as number }));
  const vwapData = sortedTimes
    .filter((t) => byTime.get(t)!.vwap !== null)
    .map((t) => ({ time: t, value: byTime.get(t)!.vwap as number }));
  const vwapUpData = sortedTimes
    .filter((t) => typeof byTime.get(t)!.vwap_upper === "number")
    .map((t) => ({ time: t, value: byTime.get(t)!.vwap_upper as number }));
  const vwapLoData = sortedTimes
    .filter((t) => typeof byTime.get(t)!.vwap_lower === "number")
    .map((t) => ({ time: t, value: byTime.get(t)!.vwap_lower as number }));
  const bbUpData = sortedTimes
    .filter((t) => typeof byTime.get(t)!.bb_upper === "number")
    .map((t) => ({ time: t, value: byTime.get(t)!.bb_upper as number }));
  const bbLoData = sortedTimes
    .filter((t) => typeof byTime.get(t)!.bb_lower === "number")
    .map((t) => ({ time: t, value: byTime.get(t)!.bb_lower as number }));

  tvCandleSeries.setData(candles);
  tvVolumeSeries?.setData(volData);
  tvEma50Series?.setData(ema50Data);
  tvEma200Series?.setData(ema200Data);
  tvVwapSeries?.setData(vwapData);
  tvVwapUpSeries?.setData(vwapUpData);
  tvVwapLoSeries?.setData(vwapLoData);
  tvBbUpperSeries?.setData(bbUpData);
  tvBbLowerSeries?.setData(bbLoData);

  for (const line of tvPriceLines) {
    tvCandleSeries.removePriceLine(line);
  }
  tvPriceLines = [];

  if (riskPlan) {
    const lines: Array<[number, string, string]> = [
      [riskPlan.entry_price, "ENTRY", colors.inkPrimary],
      [riskPlan.stop_loss, "SL", colors.sell],
      [riskPlan.take_profit_1, "TP1", colors.buy],
      [riskPlan.take_profit_2, "TP2", colors.buy],
    ];
    for (const [price, title, color] of lines) {
      tvPriceLines.push(
        tvCandleSeries.createPriceLine({
          price,
          color,
          lineWidth: 1,
          lineStyle: 2,
          axisLabelVisible: true,
          title,
        }),
      );
    }
  }

  if (datasetKey !== tvLastDatasetKey) {
    tvLastDatasetKey = datasetKey;
    const total = sortedTimes.length;
    if (total > 100) {
      tvChartInstance.timeScale().setVisibleLogicalRange({ from: total - 96, to: total + 4 });
    } else {
      tvChartInstance.timeScale().fitContent();
    }
  }
  requestAnimationFrame(() => redrawTradingViewOverlay());
  return true;
}

export function renderMeridixEquityGlowChart(
  canvas: HTMLCanvasElement,
  points: Array<{ label: string; value: number }>,
): void {
  const ctx = canvas.getContext("2d");
  if (!ctx || points.length < 2) return;
  const rect = canvas.getBoundingClientRect();
  const dpr = window.devicePixelRatio || 1;
  const w = Math.max(Math.floor(rect.width), 220);
  const h = Math.max(Math.floor(rect.height), 150);
  if (canvas.width !== Math.floor(w * dpr) || canvas.height !== Math.floor(h * dpr)) {
    canvas.width = Math.floor(w * dpr);
    canvas.height = Math.floor(h * dpr);
  }
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  const colors = readThemeTokens();
  ctx.clearRect(0, 0, w, h);

  const padL = 8;
  const padR = 12;
  const padT = 18;
  const padB = 22;
  const plotW = Math.max(w - padL - padR, 60);
  const plotH = Math.max(h - padT - padB, 60);
  const vals = points.map((p) => p.value);
  const minV = Math.min(...vals) * 0.92;
  const maxV = Math.max(...vals) * 1.06;
  const rng = Math.max(maxV - minV, 1);

  const xOf = (i: number): number => padL + (i / (points.length - 1)) * plotW;
  const yOf = (v: number): number => padT + ((maxV - v) / rng) * plotH;

  // Glowing Mint gradient fill under curve (Crypsell "Your Assets" aesthetic)
  const grad = ctx.createLinearGradient(0, padT, 0, padT + plotH);
  grad.addColorStop(0, colors.buyBg);
  grad.addColorStop(1, "rgba(0, 0, 0, 0)");

  ctx.beginPath();
  ctx.moveTo(xOf(0), padT + plotH);
  points.forEach((p, idx) => ctx.lineTo(xOf(idx), yOf(p.value)));
  ctx.lineTo(xOf(points.length - 1), padT + plotH);
  ctx.closePath();
  ctx.fillStyle = grad;
  ctx.fill();

  // Mint glowing stroke
  ctx.save();
  ctx.strokeStyle = colors.buy;
  ctx.lineWidth = 2.4;
  ctx.shadowColor = colors.buy;
  ctx.shadowBlur = 12;
  ctx.beginPath();
  points.forEach((p, idx) => {
    const x = xOf(idx);
    const y = yOf(p.value);
    if (idx === 0) ctx.moveTo(x, y);
    else ctx.lineTo(x, y);
  });
  ctx.stroke();
  ctx.restore();

  // Glowing white terminal node
  const lastIdx = points.length - 1;
  const lx = xOf(lastIdx);
  const ly = yOf(points[lastIdx].value);
  ctx.beginPath();
  ctx.arc(lx, ly, 4.5, 0, Math.PI * 2);
  ctx.fillStyle = colors.inkPrimary;
  ctx.fill();
  ctx.lineWidth = 2;
  ctx.strokeStyle = colors.buy;
  ctx.stroke();

  // X-axis labels
  ctx.fillStyle = colors.inkMuted;
  ctx.font = `10px ${colors.fontMono}`;
  const step = Math.max(1, Math.floor(points.length / 4));
  for (let i = 0; i < points.length; i += step) {
    ctx.fillText(points[i].label, Math.max(padL, xOf(i) - 10), h - 6);
  }
}

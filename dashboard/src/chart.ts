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

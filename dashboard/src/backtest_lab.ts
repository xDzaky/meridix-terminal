import type { EquityPoint, HistoricalChartBar, TradeRecord } from "./types.ts";

function readCssToken(name: string): string {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
}

export function renderEquityCurveChart(
  canvas: HTMLCanvasElement,
  points: EquityPoint[],
  currency: "IDR" | "USD",
): void {
  const ctx = canvas.getContext("2d");
  if (!ctx) return;

  const dpr = window.devicePixelRatio || 1;
  const rect = canvas.getBoundingClientRect();
  const width = Math.max(280, Math.floor(rect.width));
  const height = Math.max(200, Math.floor(rect.height));
  canvas.width = Math.floor(width * dpr);
  canvas.height = Math.floor(height * dpr);
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

  const bg = readCssToken("--bg-canvas");
  const grid = readCssToken("--border-subtle");
  const inkMuted = readCssToken("--ink-muted");
  const buyCol = readCssToken("--signal-buy");
  const sellCol = readCssToken("--signal-sell");
  const accentGold = readCssToken("--accent-gold");

  ctx.fillStyle = bg;
  ctx.fillRect(0, 0, width, height);

  if (!points.length) {
    ctx.fillStyle = inkMuted;
    ctx.font = "12px monospace";
    ctx.fillText("Run multi-year backtest to render IDR/USD equity curve...", 16, height / 2);
    return;
  }

  const padL = 12;
  const padR = 82;
  const padT = 18;
  const padB = 24;
  const plotW = Math.max(80, width - padL - padR);
  const plotH = Math.max(80, height - padT - padB);

  const values = points.map((p) => (currency === "IDR" ? p.equity_idr : p.equity_usd));
  const minVal = Math.min(...values) * 0.992;
  const maxVal = Math.max(...values) * 1.008;
  const span = Math.max(maxVal - minVal, 1e-4);

  const xOf = (idx: number): number =>
    padL + (points.length <= 1 ? 0 : (idx / (points.length - 1)) * plotW);
  const yOf = (val: number): number => padT + (1 - (val - minVal) / span) * plotH;

  // Horizontal grid + right axis labels
  ctx.strokeStyle = grid;
  ctx.lineWidth = 1;
  ctx.fillStyle = inkMuted;
  ctx.font = "10px monospace";
  for (let g = 0; g <= 4; g += 1) {
    const val = minVal + (span * g) / 4;
    const y = yOf(val);
    ctx.beginPath();
    ctx.moveTo(padL, y);
    ctx.lineTo(padL + plotW, y);
    ctx.stroke();
    const label =
      currency === "IDR"
        ? `Rp${(val / 1_000_000).toFixed(2)}M`
        : `$${val.toLocaleString("en-US", { maximumFractionDigits: 0 })}`;
    ctx.fillText(label, padL + plotW + 6, y + 3);
  }

  // Initial equity baseline
  const startY = yOf(values[0]);
  ctx.save();
  ctx.setLineDash([4, 4]);
  ctx.strokeStyle = accentGold;
  ctx.beginPath();
  ctx.moveTo(padL, startY);
  ctx.lineTo(padL + plotW, startY);
  ctx.stroke();
  ctx.restore();

  // Equity line
  const finalGain = values[values.length - 1] >= values[0];
  ctx.strokeStyle = finalGain ? buyCol : sellCol;
  ctx.lineWidth = 2;
  ctx.beginPath();
  points.forEach((pt, idx) => {
    const x = xOf(idx);
    const y = yOf(values[idx]);
    if (idx === 0) ctx.moveTo(x, y);
    else ctx.lineTo(x, y);
  });
  ctx.stroke();

  // Bottom year labels (4 cleanly spaced ticks)
  ctx.fillStyle = inkMuted;
  ctx.font = "10px monospace";
  const tickCount = Math.min(4, points.length);
  for (let k = 0; k < tickCount; k += 1) {
    const idx = tickCount <= 1 ? 0 : Math.floor((k * (points.length - 1)) / (tickCount - 1));
    const x = xOf(idx);
    const label = points[idx].timestamp_utc.slice(0, 7);
    const clampedX = Math.min(padL + plotW - 44, Math.max(padL, x - 18));
    ctx.fillText(label, clampedX, height - 6);
  }
}

export function renderHistoricalReplayChart(
  canvas: HTMLCanvasElement,
  bars: HistoricalChartBar[],
  trades: TradeRecord[],
  selectedTrade: TradeRecord | null,
): void {
  const ctx = canvas.getContext("2d");
  if (!ctx) return;

  const dpr = window.devicePixelRatio || 1;
  const rect = canvas.getBoundingClientRect();
  const width = Math.max(280, Math.floor(rect.width));
  const height = Math.max(200, Math.floor(rect.height));
  canvas.width = Math.floor(width * dpr);
  canvas.height = Math.floor(height * dpr);
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

  const bg = readCssToken("--bg-canvas");
  const grid = readCssToken("--border-subtle");
  const inkMuted = readCssToken("--ink-muted");
  const inkPrimary = readCssToken("--ink-primary");
  const buyCol = readCssToken("--signal-buy");
  const sellCol = readCssToken("--signal-sell");
  const goldCol = readCssToken("--accent-gold");
  const blueCol = readCssToken("--accent-blue");

  ctx.fillStyle = bg;
  ctx.fillRect(0, 0, width, height);

  if (!bars.length) {
    ctx.fillStyle = inkMuted;
    ctx.font = "12px monospace";
    ctx.fillText("Click a trade row below to inspect Entry / SL / BEP / TP levels...", 16, height / 2);
    return;
  }

  const padL = 12;
  const padR = 72;
  const padT = 18;
  const padB = 24;
  const plotW = Math.max(80, width - padL - padR);
  const plotH = Math.max(80, height - padT - padB);

  let minP = Math.min(...bars.map((b) => b.low));
  let maxP = Math.max(...bars.map((b) => b.high));
  if (selectedTrade) {
    minP = Math.min(minP, selectedTrade.sl_price, selectedTrade.tp1_price, selectedTrade.tp2_price);
    maxP = Math.max(maxP, selectedTrade.sl_price, selectedTrade.tp1_price, selectedTrade.tp2_price);
  }
  const span = Math.max(maxP - minP, 1e-4);
  minP -= span * 0.03;
  maxP += span * 0.03;
  const adjSpan = maxP - minP;

  const tStart = Date.parse(bars[0].timestamp_utc);
  const tEnd = Math.max(tStart + 1, Date.parse(bars[bars.length - 1].timestamp_utc));

  const xOfIdx = (idx: number): number =>
    padL + (bars.length <= 1 ? 0 : (idx / (bars.length - 1)) * plotW);
  const xOfTime = (iso: string): number => {
    const frac = Math.min(1, Math.max(0, (Date.parse(iso) - tStart) / (tEnd - tStart)));
    return padL + frac * plotW;
  };
  const yOf = (p: number): number => padT + (1 - (p - minP) / adjSpan) * plotH;

  // Grid lines
  ctx.strokeStyle = grid;
  ctx.lineWidth = 1;
  ctx.fillStyle = inkMuted;
  ctx.font = "10px monospace";
  for (let g = 0; g <= 4; g += 1) {
    const p = minP + (adjSpan * g) / 4;
    const y = yOf(p);
    ctx.beginPath();
    ctx.moveTo(padL, y);
    ctx.lineTo(padL + plotW, y);
    ctx.stroke();
    ctx.fillText(p.toFixed(0), padL + plotW + 6, y + 3);
  }

  // Historical price line
  ctx.strokeStyle = inkPrimary;
  ctx.lineWidth = 1.5;
  ctx.beginPath();
  bars.forEach((b, idx) => {
    const x = xOfIdx(idx);
    const y = yOf(b.close);
    if (idx === 0) ctx.moveTo(x, y);
    else ctx.lineTo(x, y);
  });
  ctx.stroke();

  // Plot recent trade markers (up to 120 markers for clarity)
  const visibleTrades = trades.slice(-120);
  for (const t of visibleTrades) {
    const x = xOfTime(t.entry_time);
    const y = yOf(t.entry_price);
    ctx.fillStyle = t.side === "LONG" ? buyCol : sellCol;
    ctx.beginPath();
    ctx.arc(x, y, selectedTrade?.trade_id === t.trade_id ? 5 : 2.5, 0, Math.PI * 2);
    ctx.fill();
  }

  // Selected trade horizontal levels: Entry, SL, BEP, TP1, TP2
  if (selectedTrade) {
    const drawLevel = (price: number, label: string, color: string, dashed: boolean): void => {
      const y = yOf(price);
      ctx.save();
      if (dashed) ctx.setLineDash([4, 3]);
      ctx.strokeStyle = color;
      ctx.lineWidth = 1.2;
      ctx.beginPath();
      ctx.moveTo(padL, y);
      ctx.lineTo(padL + plotW, y);
      ctx.stroke();
      ctx.fillStyle = color;
      ctx.font = "10px monospace";
      ctx.fillText(`${label} ${price.toFixed(2)}`, padL + 6, Math.max(padT + 10, y - 3));
      ctx.restore();
    };

    drawLevel(selectedTrade.entry_price, `#${selectedTrade.trade_id} ${selectedTrade.side}`, blueCol, false);
    drawLevel(selectedTrade.sl_price, "SL", sellCol, true);
    if (selectedTrade.bep_price !== null) {
      drawLevel(selectedTrade.bep_price, "BEP", goldCol, true);
    }
    drawLevel(selectedTrade.tp1_price, "TP1", buyCol, true);
    drawLevel(selectedTrade.tp2_price, "TP2", buyCol, true);
  }

  // Bottom date ticks (4 cleanly spaced ticks)
  ctx.fillStyle = inkMuted;
  ctx.font = "10px monospace";
  const tickCount = Math.min(4, bars.length);
  for (let k = 0; k < tickCount; k += 1) {
    const idx = tickCount <= 1 ? 0 : Math.floor((k * (bars.length - 1)) / (tickCount - 1));
    const clampedX = Math.min(padL + plotW - 44, Math.max(padL, xOfIdx(idx) - 18));
    ctx.fillText(bars[idx].timestamp_utc.slice(0, 7), clampedX, height - 6);
  }
}

import type { AutopsyScatterPoint, EquityPoint, HistoricalChartBar, TradeRecord } from "./types.ts";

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

  // Selected trade horizontal levels with non-overlapping Right-Axis Pill Badges (PRD v7 BUG-07 Fix)
  if (selectedTrade) {
    const levels: Array<{ price: number; label: string; color: string; dashed: boolean }> = [
      { price: selectedTrade.tp2_price, label: `TP2`, color: buyCol, dashed: true },
      { price: selectedTrade.tp1_price, label: `TP1`, color: buyCol, dashed: true },
      { price: selectedTrade.entry_price, label: `#${selectedTrade.trade_id}`, color: blueCol, dashed: false },
      { price: selectedTrade.sl_price, label: `SL`, color: sellCol, dashed: true },
    ];
    if (selectedTrade.bep_price !== null) {
      levels.push({ price: selectedTrade.bep_price, label: `BEP`, color: goldCol, dashed: true });
    }
    levels.sort((a, b) => b.price - a.price);
    let lastLabelY = -999;

    for (const lv of levels) {
      const y = yOf(lv.price);
      ctx.save();
      if (lv.dashed) ctx.setLineDash([4, 3]);
      ctx.strokeStyle = lv.color;
      ctx.lineWidth = 1.2;
      ctx.beginPath();
      ctx.moveTo(padL, y);
      ctx.lineTo(padL + plotW, y);
      ctx.stroke();

      // Right-axis pill badge (spaced >= 14px vertically to guarantee zero overlap)
      const pillY = Math.max(padT + 8, Math.min(height - padB - 8, Math.max(y, lastLabelY + 14)));
      lastLabelY = pillY;
      ctx.fillStyle = bg;
      ctx.fillRect(padL + plotW + 2, pillY - 7, padR - 4, 13);
      ctx.strokeStyle = lv.color;
      ctx.setLineDash([]);
      ctx.strokeRect(padL + plotW + 2, pillY - 7, padR - 4, 13);
      ctx.fillStyle = lv.color;
      ctx.font = "9px monospace";
      ctx.fillText(`${lv.label} ${lv.price.toFixed(0)}`, padL + plotW + 4, pillY + 3);
      ctx.restore();
    }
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

export function renderAutopsyScatterChart(
  canvas: HTMLCanvasElement,
  points: AutopsyScatterPoint[],
): void {
  const ctx = canvas.getContext("2d");
  if (!ctx) return;

  const dpr = window.devicePixelRatio || 1;
  const rect = canvas.getBoundingClientRect();
  const width = Math.max(280, Math.floor(rect.width));
  const height = Math.max(220, Math.floor(rect.height));
  canvas.width = Math.floor(width * dpr);
  canvas.height = Math.floor(height * dpr);
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

  const bg = readCssToken("--bg-canvas");
  const grid = readCssToken("--border-subtle");
  const inkMuted = readCssToken("--ink-muted");
  const buyCol = readCssToken("--signal-buy");
  const sellCol = readCssToken("--signal-sell");
  const goldCol = readCssToken("--accent-gold");

  ctx.fillStyle = bg;
  ctx.fillRect(0, 0, width, height);

  if (!points.length) {
    ctx.fillStyle = inkMuted;
    ctx.font = "12px monospace";
    ctx.fillText("Run Backtest Lab to populate MAE vs. MFE scatter plot...", 16, height / 2);
    return;
  }

  const padL = 40;
  const padR = 16;
  const padT = 16;
  const padB = 28;
  const plotW = Math.max(80, width - padL - padR);
  const plotH = Math.max(80, height - padT - padB);

  const maxMae = Math.max(1.5, ...points.map((p) => p.mae_r));
  const maxMfe = Math.max(3.0, ...points.map((p) => p.mfe_r));

  const xOf = (mae: number): number => padL + (Math.min(mae, maxMae) / maxMae) * plotW;
  const yOf = (mfe: number): number => padT + (1 - Math.min(mfe, maxMfe) / maxMfe) * plotH;

  ctx.strokeStyle = grid;
  ctx.lineWidth = 1;
  ctx.fillStyle = inkMuted;
  ctx.font = "10px monospace";
  for (let g = 0; g <= 4; g += 1) {
    const mfe = (maxMfe * g) / 4;
    const y = yOf(mfe);
    ctx.beginPath();
    ctx.moveTo(padL, y);
    ctx.lineTo(padL + plotW, y);
    ctx.stroke();
    ctx.fillText(`${mfe.toFixed(1)}R`, 4, y + 3);
  }
  ctx.fillText("MAE (Adverse R) ->", padL + plotW / 2 - 48, height - 6);

  for (const pt of points) {
    const x = xOf(pt.mae_r);
    const y = yOf(pt.mfe_r);
    ctx.fillStyle =
      pt.bucket === "WIN_OR_BEP"
        ? buyCol
        : pt.bucket === "SL_PROFIT_GIVEBACK"
          ? goldCol
          : sellCol;
    ctx.beginPath();
    ctx.arc(x, y, 3.5, 0, Math.PI * 2);
    ctx.fill();
  }
}

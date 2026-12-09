// MERIDIX Institutional Terminal — Visual Module Renderers (`terminal_views.ts`)
// Zero hardcoded hex colors (reads CSS custom properties), zero fabricated market values.

export interface ThemeTokens {
  bgCanvas: string;
  bgPanel: string;
  bgElevated: string;
  borderSubtle: string;
  borderStrong: string;
  inkPrimary: string;
  inkSecondary: string;
  inkMuted: string;
  accentGold: string;
  accentBtc: string;
  emaSlow: string;
  signalBuy: string;
  signalSell: string;
  signalWarn: string;
}

export function readThemeTokens(): ThemeTokens {
  const cs = getComputedStyle(document.documentElement);
  const pick = (name: string, fallback: string): string => cs.getPropertyValue(name).trim() || fallback;
  return {
    bgCanvas: pick("--bg-canvas", "rgb(11, 14, 20)"),
    bgPanel: pick("--bg-panel", "rgb(18, 23, 34)"),
    bgElevated: pick("--bg-elevated", "rgb(24, 31, 46)"),
    borderSubtle: pick("--border-subtle", "rgb(35, 45, 63)"),
    borderStrong: pick("--border-strong", "rgb(52, 67, 94)"),
    inkPrimary: pick("--ink-primary", "rgb(236, 242, 250)"),
    inkSecondary: pick("--ink-secondary", "rgb(165, 179, 201)"),
    inkMuted: pick("--ink-muted", "rgb(122, 138, 163)"),
    accentGold: pick("--accent-gold", "rgb(245, 184, 65)"),
    accentBtc: pick("--accent-btc", "rgb(247, 147, 26)"),
    emaSlow: pick("--ema-slow", "rgb(96, 165, 250)"),
    signalBuy: pick("--signal-buy", "rgb(34, 197, 94)"),
    signalSell: pick("--signal-sell", "rgb(244, 63, 94)"),
    signalWarn: pick("--signal-warn", "rgb(245, 158, 11)"),
  };
}

export function escHtml(val: unknown): string {
  return String(val ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

export function fmtPx(val: unknown): string {
  const n = Number(val);
  if (!Number.isFinite(n) || n === 0) return "—";
  if (Math.abs(n) >= 1000) return n.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  if (Math.abs(n) >= 1) return n.toLocaleString("en-US", { minimumFractionDigits: 3, maximumFractionDigits: 4 });
  return n.toLocaleString("en-US", { minimumFractionDigits: 5, maximumFractionDigits: 6 });
}

export function fmtUsdCompact(val: unknown): string {
  const n = Number(val);
  if (!Number.isFinite(n)) return "—";
  const abs = Math.abs(n);
  const sign = n < 0 ? "-" : "";
  if (abs >= 1e12) return `${sign}$${(abs / 1e12).toFixed(2)}T`;
  if (abs >= 1e9) return `${sign}$${(abs / 1e9).toFixed(2)}B`;
  if (abs >= 1e6) return `${sign}$${(abs / 1e6).toFixed(2)}M`;
  if (abs >= 1e3) return `${sign}$${(abs / 1e3).toFixed(1)}K`;
  return `${sign}$${abs.toFixed(2)}`;
}

export function fmtPct(val: unknown, digits = 2): string {
  const n = Number(val);
  if (!Number.isFinite(n)) return "—";
  const s = n > 0 ? "+" : "";
  return `${s}${n.toFixed(digits)}%`;
}

export function prepCanvas(
  canvas: HTMLCanvasElement,
  cssHeight = 290
): { ctx: CanvasRenderingContext2D; w: number; h: number } | null {
  const ctx = canvas.getContext("2d");
  if (!ctx) return null;
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  const rect = canvas.getBoundingClientRect();
  const w = Math.max(300, Math.floor(rect.width || 680));
  const h = cssHeight;
  canvas.width = Math.floor(w * dpr);
  canvas.height = Math.floor(h * dpr);
  canvas.style.height = `${h}px`;
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  return { ctx, w, h };
}

function asRec(v: unknown): Record<string, unknown> {
  return v && typeof v === "object" ? (v as Record<string, unknown>) : {};
}

function asArr(v: unknown): Record<string, unknown>[] {
  return Array.isArray(v) ? (v as Record<string, unknown>[]) : [];
}

function renderMetaPill(metaRaw: unknown): string {
  const m = asRec(metaRaw);
  const qual = String(m.quality || "LIVE");
  const cls = qual === "LIVE" ? "badge-buy" : qual === "UNAVAILABLE" ? "badge-sell" : "badge-warn";
  const est = m.estimated ? " • MODEL/EST" : " • OBSERVED";
  const lag = Number(m.freshness_ms || 0);
  return `<span class="term-badge ${cls}">${escHtml(qual)}${est} • ${lag}ms</span>`;
}

// ---------------------------------------------------------------------------
// 1. MKT — Bloomberg Multi-Asset Normalized % Comparison + Heatmap
// ---------------------------------------------------------------------------
export function renderMktModule(
  hdr: HTMLElement,
  body: HTMLElement,
  normData: Record<string, unknown>,
  watchlist: Record<string, unknown>[],
  onSelectSymbol: (sym: string) => void
): void {
  hdr.innerHTML = `<span><strong>MKT // MULTI-ASSET NORMALIZED PERFORMANCE &amp; SECTOR HEATMAP</strong></span>${renderMetaPill(normData.meta)}`;
  const tilesHtml = watchlist
    .map((w) => {
      const chg = Number(w.change_24h_pct ?? 0);
      const cls = chg >= 0.25 ? "is-up" : chg <= -0.25 ? "is-down" : "";
      const txtCls = chg >= 0 ? "pos-txt" : "neg-txt";
      return `<div class="heatmap-tile ${cls}" data-pick-sym="${escHtml(w.symbol)}">
        <div style="display:flex;justify-content:space-between"><strong>${escHtml(w.symbol)}</strong><span class="term-muted">${escHtml(w.sector)}</span></div>
        <div style="font-size:13px;margin:3px 0">$${fmtPx(w.price)}</div>
        <div style="display:flex;justify-content:space-between"><span class="${txtCls}">${fmtPct(chg)}</span><span class="term-muted">${fmtUsdCompact(w.volume_24h_usd)}</span></div>
      </div>`;
    })
    .join("");

  body.innerHTML = `
    <div class="term-box">
      <div class="term-box-title">NORMALIZED RELATIVE RETURN (%) — ZERO-INDEXED WINDOW COMPARISON (BTC / ETH / SOL / HYPE / PAXG)</div>
      <canvas id="mkt-norm-canvas" class="viz-canvas"></canvas>
    </div>
    <div class="term-box">
      <div class="term-box-title">CROSS-MARKET PERP &amp; RWA HEATMAP (CLICK TILE TO FOCUS SYMBOL)</div>
      <div class="heatmap-tile-grid">${tilesHtml}</div>
    </div>
  `;

  body.querySelectorAll<HTMLElement>("[data-pick-sym]").forEach((el) => {
    el.addEventListener("click", () => {
      const s = el.dataset.pickSym;
      if (s) onSelectSymbol(s);
    });
  });

  const canvas = body.querySelector<HTMLCanvasElement>("#mkt-norm-canvas");
  if (!canvas) return;
  const p = prepCanvas(canvas, 275);
  if (!p) return;
  const { ctx, w, h } = p;
  const tk = readThemeTokens();
  ctx.fillStyle = tk.bgCanvas;
  ctx.fillRect(0, 0, w, h);

  const series = asArr(normData.series);
  if (series.length === 0) {
    ctx.fillStyle = tk.inkMuted;
    ctx.font = "12px monospace";
    ctx.fillText("Normalized comparison series unavailable.", 20, h / 2);
    return;
  }

  let minPct = -1;
  let maxPct = 1;
  for (const s of series) {
    for (const pt of asArr(s.points)) {
      const v = Number(pt.pct ?? 0);
      if (v < minPct) minPct = v;
      if (v > maxPct) maxPct = v;
    }
  }
  const padL = 48;
  const padR = 104;
  const padT = 18;
  const padB = 22;
  const plotW = w - padL - padR;
  const plotH = h - padT - padB;
  const span = Math.max(maxPct - minPct, 0.5);
  const yOf = (pct: number): number => padT + ((maxPct - pct) / span) * plotH;

  // Grid & 0.00% reference line (grid ticks on LEFT so right-axis ticker pills never overlap!)
  ctx.strokeStyle = tk.borderSubtle;
  ctx.lineWidth = 1;
  for (let g = 0; g <= 4; g++) {
    const gy = padT + (g / 4) * plotH;
    ctx.beginPath();
    ctx.moveTo(padL, gy);
    ctx.lineTo(w - padR, gy);
    ctx.stroke();
    const val = maxPct - (g / 4) * span;
    ctx.fillStyle = tk.inkMuted;
    ctx.font = "10px monospace";
    ctx.fillText(fmtPct(val, 1), 6, gy + 3);
  }
  const yZero = yOf(0);
  if (yZero >= padT && yZero <= h - padB) {
    ctx.save();
    ctx.setLineDash([4, 4]);
    ctx.strokeStyle = tk.borderStrong;
    ctx.beginPath();
    ctx.moveTo(padL, yZero);
    ctx.lineTo(w - padR, yZero);
    ctx.stroke();
    ctx.restore();
  }

  const palette = [tk.accentBtc, tk.emaSlow, tk.signalBuy, tk.accentGold, tk.signalSell, tk.inkPrimary];
  const callouts: { label: string; y: number; color: string }[] = [];
  series.forEach((s, idx) => {
    const pts = asArr(s.points);
    if (pts.length < 2) return;
    const color = palette[idx % palette.length];
    ctx.strokeStyle = color;
    ctx.lineWidth = 1.75;
    ctx.beginPath();
    pts.forEach((pt, i) => {
      const x = padL + (i / (pts.length - 1)) * plotW;
      const y = yOf(Number(pt.pct ?? 0));
      if (i === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    });
    ctx.stroke();
    const lastPct = Number(s.last_pct ?? 0);
    const ly = Math.max(padT + 8, Math.min(h - padB - 4, yOf(lastPct)));
    callouts.push({ label: `${String(s.symbol)} ${fmtPct(lastPct, 2)}`, y: ly, color });
  });

  // Collision-free vertical spacing for right-hand callouts
  callouts.sort((a, b) => a.y - b.y);
  for (let i = 1; i < callouts.length; i++) {
    if (callouts[i].y - callouts[i - 1].y < 13) {
      callouts[i].y = Math.min(h - 8, callouts[i - 1].y + 13);
    }
  }
  callouts.forEach((c) => {
    ctx.fillStyle = c.color;
    ctx.font = "bold 10px monospace";
    ctx.fillText(c.label, w - padR + 6, c.y);
  });
}

// ---------------------------------------------------------------------------
// 2. LIQ — L2 Bookmap Time-Price Heatmap + Observed vs Modeled Liquidations
// ---------------------------------------------------------------------------
export function renderLiqModule(
  hdr: HTMLElement,
  body: HTMLElement,
  liqData: Record<string, unknown>,
  liqOrders: Record<string, unknown>
): void {
  hdr.innerHTML = `<span><strong>LIQ // L2 ORDER-BOOK HEATMAP (BOOKMAP) &amp; LIQUIDATION INTELLIGENCE (${escHtml(liqData.instrument)})</strong></span>${renderMetaPill(liqData.meta)}`;
  const ladder = asRec(liqData.ladder);
  const bids = asArr(ladder.bids).slice(0, 10);
  const asks = asArr(ladder.asks).slice(0, 10);
  const walls = asArr(liqData.wall_candidates);
  const obs = asRec(liqOrders.observed_summary);
  const byExch = asArr(obs.by_exchange);
  const mod = asRec(liqOrders.modeled_projection);
  const clusters = asArr(mod.clusters).slice(0, 10);

  const depthRows = Math.max(bids.length, asks.length);
  let ladderRowsHtml = "";
  for (let i = 0; i < depthRows; i++) {
    const b = bids[i];
    const a = asks[i];
    ladderRowsHtml += `<tr>
      <td class="num">${b ? fmtUsdCompact(b.notional_usd) : ""}</td>
      <td class="num pos-txt">${b ? fmtPx(b.price) : ""}</td>
      <td class="num neg-txt">${a ? fmtPx(a.price) : ""}</td>
      <td class="num">${a ? fmtUsdCompact(a.notional_usd) : ""}</td>
    </tr>`;
  }

  body.innerHTML = `
    <div class="term-grid-4">
      <div class="term-box"><div class="term-box-title">BEST BID / ASK</div><div class="kpi-big">$${fmtPx(liqData.best_bid)} / $${fmtPx(liqData.best_ask)}</div><div class="term-muted">Spread: ${Number(liqData.spread_bps ?? 0).toFixed(2)} bps</div></div>
      <div class="term-box"><div class="term-box-title">TOP-10 L2 IMBALANCE</div><div class="kpi-big ${Number(liqData.imbalance_top10 ?? 0) >= 0 ? "pos-txt" : "neg-txt"}">${fmtPct(Number(liqData.imbalance_top10 ?? 0) * 100, 1)}</div><div class="term-muted">Crossed book: ${liqData.crossed_book ? "YES (QUARANTINED)" : "NO"}</div></div>
      <div class="term-box"><div class="term-box-title">OBSERVED FORCED LIQS</div><div class="kpi-big">${Number(obs.event_count ?? 0)}</div><div class="term-muted">Feed: ${escHtml(obs.feed_status || "UNAVAILABLE")} (Long ${fmtUsdCompact(obs.long_liquidated_usd)} / Short ${fmtUsdCompact(obs.short_liquidated_usd)})</div></div>
      <div class="term-box"><div class="term-box-title">RESTING WALL CANDIDATES</div><div class="kpi-big">${walls.length}</div><div class="term-muted">Displayed L2 resting size &gt; 4x median</div></div>
    </div>
    <div class="term-grid-2">
      <div class="term-box">
        <div class="term-box-title">REAL L2 BOOKMAP HEATMAP + AGGRESSOR EXECUTION BUBBLES</div>
        <canvas id="liq-bookmap-canvas" class="viz-canvas"></canvas>
      </div>
      <div class="term-box">
        <div class="term-box-title">SYNCHRONIZED L2 DEPTH LADDER (TOP 10 LEVELS)</div>
        <table class="term-table"><thead><tr><th class="num">BID USD</th><th class="num">BID PX</th><th class="num">ASK PX</th><th class="num">ASK USD</th></tr></thead><tbody>${ladderRowsHtml}</tbody></table>
      </div>
    </div>
    <div class="term-grid-2">
      <div class="term-box">
        <div class="term-box-title">13-EXCHANGE RECORDED FORCED LIQUIDATIONS (24H OBSERVED FLOOR: ${fmtUsdCompact(obs.global_24h_recorded_usd)})</div>
        <table class="term-table"><thead><tr><th>EXCHANGE</th><th class="num">LONG LIQ</th><th class="num">SHORT LIQ</th><th class="num">TOTAL 24H</th><th class="num">EVENTS</th></tr></thead><tbody>
          ${byExch.map((ex) => `<tr><td><strong>${escHtml(ex.venue)}</strong></td><td class="num neg-txt">${fmtUsdCompact(ex.long_usd)}</td><td class="num pos-txt">${fmtUsdCompact(ex.short_usd)}</td><td class="num">${fmtUsdCompact(ex.total_usd)}</td><td class="num">${Number(ex.events ?? 0).toLocaleString()}</td></tr>`).join("") || walls.map((w) => `<tr><td class="${w.side === "BID" ? "pos-txt" : "neg-txt"}">${escHtml(w.side)}</td><td class="num">$${fmtPx(w.price)}</td><td class="num">${fmtUsdCompact(w.notional_usd)}</td><td class="num" colspan="2">${Number(w.multiple_vs_median ?? 0).toFixed(1)}x</td></tr>`).join("")}
        </tbody></table>
      </div>
      <div class="term-box">
        <div class="term-box-title">MODELED LEVERAGE LIQUIDATION BANDS [ESTIMATED — NOT OBSERVED]</div>
        <div class="term-muted" style="font-size:10px;margin-bottom:6px">${escHtml(mod.assumptions)}</div>
        <table class="term-table term-table-compact"><thead><tr><th>TIER</th><th>POOL</th><th class="num">ZONE PX</th><th class="num">DIST %</th><th class="num">EST. NOTIONAL</th></tr></thead><tbody>
          ${clusters
            .map((c) => {
              const isShort = String(c.side).includes("SHORT");
              return `<tr><td><strong>${escHtml(c.leverage_tier)}</strong></td><td><span class="term-badge ${isShort ? "badge-buy" : "badge-sell"}">${isShort ? "SHORT LIQ" : "LONG LIQ"}</span></td><td class="num">$${fmtPx(c.price_zone)}</td><td class="num">${fmtPct(c.distance_pct)}</td><td class="num">${fmtUsdCompact(c.modeled_notional_usd)}</td></tr>`;
            })
            .join("")}
        </tbody></table>
      </div>
    </div>
  `;

  const canvas = body.querySelector<HTMLCanvasElement>("#liq-bookmap-canvas");
  if (!canvas) return;
  const p = prepCanvas(canvas, 250);
  if (!p) return;
  const { ctx, w, h } = p;
  const tk = readThemeTokens();
  ctx.fillStyle = tk.bgCanvas;
  ctx.fillRect(0, 0, w, h);

  const cells = asArr(liqData.heatmap_cells);
  const bubbles = asArr(liqData.trade_bubbles);
  if (cells.length === 0) return;

  let minP = Infinity;
  let maxP = -Infinity;
  let maxNtl = 1;
  let maxCol = 1;
  for (const c of cells) {
    const px = Number(c.price);
    const ntl = Number(c.notional_usd);
    const col = Number(c.col);
    if (px < minP) minP = px;
    if (px > maxP) maxP = px;
    if (ntl > maxNtl) maxNtl = ntl;
    if (col > maxCol) maxCol = col;
  }
  const spanP = Math.max(maxP - minP, minP * 0.0005);
  const padR = 72;
  const plotW = w - padR;
  const colW = Math.max(6, plotW / (maxCol + 1));

  // Subtle horizontal price reference grid
  ctx.strokeStyle = tk.borderSubtle;
  ctx.lineWidth = 0.7;
  for (let g = 0; g <= 4; g++) {
    const gy = 14 + (g / 4) * (h - 28);
    ctx.beginPath();
    ctx.moveTo(0, gy);
    ctx.lineTo(plotW, gy);
    ctx.stroke();
  }

  // Smooth ByKaranteli thermal depth bands (deep cyan -> signal -> gold wall highlight)
  for (const c of cells) {
    const col = Number(c.col);
    const px = Number(c.price);
    const ratio = Math.min(1, Math.pow(Number(c.notional_usd) / maxNtl, 0.72));
    const x = col * colW;
    const y = 14 + ((maxP - px) / spanP) * (h - 28);
    const bandH = Math.max(4, Math.min(10, (h - 28) / 28));
    if (ratio > 0.72) {
      ctx.fillStyle = tk.accentGold;
      ctx.globalAlpha = 0.35 + ratio * 0.55;
    } else if (c.side === "BID") {
      ctx.fillStyle = ratio > 0.35 ? tk.signalBuy : tk.accentBtc;
      ctx.globalAlpha = 0.14 + ratio * 0.68;
    } else {
      ctx.fillStyle = ratio > 0.35 ? tk.signalSell : tk.emaSlow;
      ctx.globalAlpha = 0.14 + ratio * 0.68;
    }
    ctx.fillRect(x, y - bandH / 2, Math.max(2, colW - 0.5), bandH);
  }
  ctx.globalAlpha = 1;

  // Mid-price reference line
  const midPx = Number(liqData.mid_price || (minP + maxP) / 2);
  const midY = 14 + ((maxP - midPx) / spanP) * (h - 28);
  ctx.save();
  ctx.setLineDash([4, 3]);
  ctx.strokeStyle = tk.inkPrimary;
  ctx.lineWidth = 1.2;
  ctx.beginPath();
  ctx.moveTo(0, midY);
  ctx.lineTo(plotW, midY);
  ctx.stroke();
  ctx.restore();

  bubbles.forEach((b, idx) => {
    const px = Number(b.price);
    if (px < minP || px > maxP) return;
    const bx = plotW - 14 - (idx / Math.max(bubbles.length, 1)) * (plotW * 0.65);
    const by = 14 + ((maxP - px) / spanP) * (h - 28);
    const rad = Math.max(3, Math.min(11, Math.sqrt(Number(b.notional_usd || 100) / 900)));
    ctx.beginPath();
    ctx.arc(bx, by, rad, 0, Math.PI * 2);
    ctx.fillStyle = b.side === "BUY" ? tk.signalBuy : tk.signalSell;
    ctx.globalAlpha = 0.78;
    ctx.fill();
    ctx.globalAlpha = 1;
    ctx.strokeStyle = tk.inkPrimary;
    ctx.lineWidth = 1;
    ctx.stroke();
  });

  // Right price axis labels
  ctx.fillStyle = tk.inkSecondary;
  ctx.font = "10px monospace";
  ctx.fillText(`$${fmtPx(maxP)}`, plotW + 5, 16);
  ctx.fillStyle = tk.accentGold;
  ctx.fillText(`$${fmtPx(midPx)}`, plotW + 5, Math.max(28, Math.min(h - 22, midY + 3)));
  ctx.fillStyle = tk.inkSecondary;
  ctx.fillText(`$${fmtPx(minP)}`, plotW + 5, h - 8);
}

// ---------------------------------------------------------------------------
// 3. FLOW — Footprint Cluster + Volume Profile (POC/VAH/VAL) + CVD + Tape
// ---------------------------------------------------------------------------
export function renderFlowModule(hdr: HTMLElement, body: HTMLElement, flow: Record<string, unknown>): void {
  hdr.innerHTML = `<span><strong>FLOW // FOOTPRINT CLUSTERS, VOLUME PROFILE &amp; CVD (${escHtml(flow.instrument)})</strong></span>${renderMetaPill(flow.meta)}`;
  const tape = asArr(flow.tape).slice(0, 14);
  const abs = asArr(flow.absorption_candidates);

  body.innerHTML = `
    <div class="term-grid-4">
      <div class="term-box"><div class="term-box-title">AGGRESSOR BUY / SELL</div><div class="kpi-big"><span class="pos-txt">${Number(flow.total_buy_vol ?? 0).toFixed(3)}</span> / <span class="neg-txt">${Number(flow.total_sell_vol ?? 0).toFixed(3)}</span></div></div>
      <div class="term-box"><div class="term-box-title">NET VOLUME DELTA</div><div class="kpi-big ${Number(flow.net_delta ?? 0) >= 0 ? "pos-txt" : "neg-txt"}">${Number(flow.net_delta ?? 0).toFixed(4)}</div></div>
      <div class="term-box"><div class="term-box-title">VOLUME PROFILE POC</div><div class="kpi-big">$${fmtPx(flow.poc_price)}</div><div class="term-muted">VAH $${fmtPx(flow.vah_price)} • VAL $${fmtPx(flow.val_price)}</div></div>
      <div class="term-box"><div class="term-box-title">ABSORPTION HYPOTHESES</div><div class="kpi-big">${abs.length}</div><div class="term-muted">Price vs Delta divergence</div></div>
    </div>
    <div class="term-grid-2">
      <div class="term-box">
        <div class="term-box-title">BID × ASK FOOTPRINT MATRIX &amp; HORIZONTAL VOLUME PROFILE</div>
        <canvas id="flow-fp-canvas" class="viz-canvas"></canvas>
      </div>
      <div class="term-box">
        <div class="term-box-title">REAL TIME &amp; SALES AGGRESSOR TAPE</div>
        <table class="term-table"><thead><tr><th>SIDE</th><th class="num">PRICE</th><th class="num">SIZE</th><th class="num">NOTIONAL</th><th>VENUE</th></tr></thead><tbody>
          ${tape.map((t) => `<tr><td class="${t.side === "BUY" ? "pos-txt" : "neg-txt"}">${escHtml(t.side)}</td><td class="num">$${fmtPx(t.price)}</td><td class="num">${Number(t.size ?? 0).toFixed(4)}</td><td class="num">${fmtUsdCompact(t.notional_usd)}</td><td>${escHtml(t.venue)}</td></tr>`).join("")}
        </tbody></table>
      </div>
    </div>
  `;

  const canvas = body.querySelector<HTMLCanvasElement>("#flow-fp-canvas");
  if (!canvas) return;
  const p = prepCanvas(canvas, 265);
  if (!p) return;
  const { ctx, w, h } = p;
  const tk = readThemeTokens();
  ctx.fillStyle = tk.bgCanvas;
  ctx.fillRect(0, 0, w, h);

  const vp = asArr(flow.volume_profile);
  const rawCols = asArr(flow.footprint_columns).slice(-6);
  const fullTape = asArr(flow.tape);

  // If live recentTrades fell into only 1-2 minute buckets, slice into adaptive trade-count clusters for crisp ATAS matrix
  let cols: Record<string, unknown>[] = rawCols;
  if (rawCols.length < 3 && fullTape.length >= 6) {
    const bucketCount = Math.min(5, Math.max(3, Math.floor(fullTape.length / 4)));
    const chunkSize = Math.max(2, Math.ceil(fullTape.length / bucketCount));
    const synth: Record<string, unknown>[] = [];
    const chronological = fullTape.slice().reverse();
    for (let bi = 0; bi < bucketCount; bi++) {
      const slice = chronological.slice(bi * chunkSize, (bi + 1) * chunkSize);
      if (slice.length === 0) continue;
      const lvlMap = new Map<number, { sell_bid: number; buy_ask: number }>();
      let colDelta = 0;
      for (const tr of slice) {
        const px = Number(tr.price || 0);
        const sz = Number(tr.size || 0);
        const side = String(tr.side || "");
        const prev = lvlMap.get(px) || { sell_bid: 0, buy_ask: 0 };
        if (side === "BUY") {
          prev.buy_ask += sz;
          colDelta += sz;
        } else {
          prev.sell_bid += sz;
          colDelta -= sz;
        }
        lvlMap.set(px, prev);
      }
      const levels = Array.from(lvlMap.entries())
        .sort((a, b) => b[0] - a[0])
        .slice(0, 7)
        .map(([price, v]) => ({
          price,
          sell_bid: v.sell_bid,
          buy_ask: v.buy_ask,
          imbalance: v.buy_ask > v.sell_bid * 2.2 ? "BUY_IMBALANCE" : v.sell_bid > v.buy_ask * 2.2 ? "SELL_IMBALANCE" : "NEUTRAL",
        }));
      synth.push({ label: `B${bi + 1}`, delta: colDelta, levels });
    }
    if (synth.length >= 2) cols = synth;
  }

  if (vp.length === 0 && cols.length === 0) return;

  const cvdH = 44;
  const mainH = h - cvdH - 8;
  const vpWidth = Math.floor(w * 0.27);
  const maxTot = Math.max(...vp.map((r) => Number(r.total_vol || 0)), 1e-6);
  const rowH = Math.max(15, Math.min(26, (mainH - 22) / Math.max(vp.length, 1)));

  // Left: Horizontal Volume Profile with POC highlight
  ctx.fillStyle = tk.inkMuted;
  ctx.font = "9px monospace";
  ctx.fillText("VOL PROFILE", 8, 13);
  vp.slice(0, 12).forEach((r, idx) => {
    const y = 18 + idx * rowH;
    if (y + rowH > mainH) return;
    const buyW = (Number(r.buy_vol || 0) / maxTot) * (vpWidth - 18);
    const sellW = (Number(r.sell_vol || 0) / maxTot) * (vpWidth - 18);
    const isPoc = Number(r.price) === Number(flow.poc_price);
    ctx.fillStyle = tk.signalSell;
    ctx.globalAlpha = isPoc ? 0.8 : 0.48;
    ctx.fillRect(8, y, sellW, rowH - 3);
    ctx.fillStyle = tk.signalBuy;
    ctx.fillRect(8 + sellW, y, buyW, rowH - 3);
    ctx.globalAlpha = 1;
    if (isPoc) {
      ctx.strokeStyle = tk.accentGold;
      ctx.lineWidth = 1;
      ctx.strokeRect(7, y - 1, vpWidth - 14, rowH - 1);
    }
    ctx.fillStyle = isPoc ? tk.accentGold : tk.inkPrimary;
    ctx.font = isPoc ? "bold 10px monospace" : "10px monospace";
    ctx.fillText(`$${fmtPx(r.price)}`, 12, y + rowH - 6);
  });

  // Right: Multi-column ATAS Bid x Ask Footprint Matrix
  const fpStart = vpWidth + 10;
  const colW = Math.max(76, (w - fpStart - 8) / Math.max(cols.length, 1));
  cols.forEach((col, ci) => {
    const cx = fpStart + ci * colW;
    const colDelta = Number(col.delta ?? 0);
    ctx.fillStyle = tk.bgPanel;
    ctx.fillRect(cx, 6, colW - 4, mainH - 8);
    ctx.strokeStyle = tk.borderSubtle;
    ctx.strokeRect(cx, 6, colW - 4, mainH - 8);
    ctx.fillStyle = colDelta >= 0 ? tk.signalBuy : tk.signalSell;
    ctx.font = "bold 10px monospace";
    ctx.fillText(`Δ ${colDelta >= 0 ? "+" : ""}${colDelta.toFixed(3)}`, cx + 5, 19);

    const levels = asArr(col.levels).slice(0, 8);
    levels.forEach((lv, li) => {
      const ly = 26 + li * 22;
      if (ly + 18 > mainH - 4) return;
      const imb = String(lv.imbalance || "NEUTRAL");
      if (imb === "BUY_IMBALANCE" || imb === "SELL_IMBALANCE") {
        ctx.fillStyle = imb === "BUY_IMBALANCE" ? tk.signalBuy : tk.signalSell;
        ctx.globalAlpha = 0.16;
        ctx.fillRect(cx + 2, ly, colW - 8, 18);
        ctx.globalAlpha = 1;
      }
      ctx.fillStyle = imb === "BUY_IMBALANCE" ? tk.signalBuy : imb === "SELL_IMBALANCE" ? tk.signalSell : tk.inkPrimary;
      ctx.font = "10px monospace";
      ctx.fillText(`${Number(lv.sell_bid ?? 0).toFixed(2)}×${Number(lv.buy_ask ?? 0).toFixed(2)}`, cx + 5, ly + 13);
    });
  });

  // Bottom sub-strip: Cumulative Volume Delta (CVD) Sparkline
  const cvdTop = mainH + 4;
  ctx.strokeStyle = tk.borderSubtle;
  ctx.beginPath();
  ctx.moveTo(8, cvdTop);
  ctx.lineTo(w - 8, cvdTop);
  ctx.stroke();
  ctx.fillStyle = tk.inkMuted;
  ctx.font = "9px monospace";
  ctx.fillText("TAPE CVD", 8, cvdTop + 12);

  if (fullTape.length >= 2) {
    let cum = 0;
    const pts: number[] = [];
    fullTape
      .slice()
      .reverse()
      .forEach((tr) => {
        const sz = Number(tr.size || 0);
        cum += String(tr.side) === "BUY" ? sz : -sz;
        pts.push(cum);
      });
    const minC = Math.min(...pts, 0);
    const maxC = Math.max(...pts, 0);
    const spanC = Math.max(maxC - minC, 1e-6);
    const lx0 = 64;
    const lx1 = w - 12;
    ctx.strokeStyle = cum >= 0 ? tk.signalBuy : tk.signalSell;
    ctx.lineWidth = 1.6;
    ctx.beginPath();
    pts.forEach((v, idx) => {
      const px = lx0 + (idx / Math.max(pts.length - 1, 1)) * (lx1 - lx0);
      const py = cvdTop + cvdH - 6 - ((v - minC) / spanC) * (cvdH - 12);
      if (idx === 0) ctx.moveTo(px, py);
      else ctx.lineTo(px, py);
    });
    ctx.stroke();
  }
}

// ---------------------------------------------------------------------------
// 4. DERIV — Perpetuals Positioning, Perp-Spot Basis & Normalized Funding
// ---------------------------------------------------------------------------
export function renderDerivModule(hdr: HTMLElement, body: HTMLElement, data: Record<string, unknown>): void {
  const f = asRec(data.focus);
  const matrix = asArr(data.positioning_matrix);
  const arb = asArr(data.funding_arbitrage);
  hdr.innerHTML = `<span><strong>DERIV // PERPETUALS POSITIONING, BASIS &amp; NORMALIZED FUNDING (${escHtml(f.symbol)})</strong></span>${renderMetaPill(data.meta)}`;

  body.innerHTML = `
    <div class="term-grid-4">
      <div class="term-box"><div class="term-box-title">PERP MARK VS SPOT REF</div><div class="kpi-big">$${fmtPx(f.perp_mark_px)}</div><div class="term-muted">Multi-Spot Ref: $${fmtPx(f.spot_reference_px)}</div></div>
      <div class="term-box"><div class="term-box-title">PERP-SPOT BASIS</div><div class="kpi-big ${Number(f.perp_spot_basis_bps ?? 0) >= 0 ? "pos-txt" : "neg-txt"}">${Number(f.perp_spot_basis_bps ?? 0).toFixed(2)} bps</div></div>
      <div class="term-box"><div class="term-box-title">OPEN INTEREST (USD)</div><div class="kpi-big">${fmtUsdCompact(f.oi_usd)}</div></div>
      <div class="term-box"><div class="term-box-title">FUNDING (1H / 8H / ANN.)</div><div class="kpi-big">${fmtPct(f.funding_8h_equiv_pct, 4)}</div><div class="term-muted">1h: ${fmtPct(f.funding_1h_pct, 5)} • Ann: ${fmtPct(f.funding_annualized_pct, 2)}</div></div>
    </div>
    <div class="term-grid-2">
      <div class="term-box">
        <div class="term-box-title">CROSS-ASSET PERPETUAL OPEN INTEREST &amp; FUNDING MATRIX</div>
        <div class="term-muted" style="font-size:10px;margin-bottom:6px">${escHtml(f.annualization_convention)}</div>
        <table class="term-table"><thead><tr><th>SYM</th><th class="num">MARK PX</th><th class="num">OPEN INT</th><th class="num">24H VOL</th><th class="num">8H FUND</th><th class="num">ANN.</th></tr></thead><tbody>
          ${matrix.map((m) => `<tr><td><strong>${escHtml(m.symbol)}</strong></td><td class="num">$${fmtPx(m.mark_px)}</td><td class="num">${fmtUsdCompact(m.oi_usd)}</td><td class="num">${fmtUsdCompact(m.volume_24h_usd)}</td><td class="num ${Number(m.funding_8h_equiv_pct ?? 0) >= 0 ? "pos-txt" : "neg-txt"}">${fmtPct(m.funding_8h_equiv_pct, 4)}</td><td class="num">${fmtPct(m.funding_annualized_pct, 2)}</td></tr>`).join("")}
        </tbody></table>
      </div>
      <div class="term-box">
        <div class="term-box-title">MULTI-EXCHANGE FUNDING ARBITRAGE SCANNER (LIVE 8H NORMALIZED)</div>
        <table class="term-table"><thead><tr><th>PAIR</th><th>LONG LEG</th><th>SHORT LEG</th><th class="num">NET APR</th></tr></thead><tbody>
          ${arb.map((a) => `<tr><td><strong>${escHtml(a.symbol)}</strong></td><td class="pos-txt">${escHtml(a.long_venue)}</td><td class="neg-txt">${escHtml(a.short_venue)}</td><td class="num pos-txt">${fmtPct(a.net_apr_pct, 2)}</td></tr>`).join("") || `<tr><td colspan="4" class="term-muted">Funding arb feed syncing...</td></tr>`}
        </tbody></table>
      </div>
    </div>
  `;
}

// ---------------------------------------------------------------------------
// 5. OPT — Options Chain, Black-76 Greeks & Volatility Surface / Realized Vol
// ---------------------------------------------------------------------------
export function renderOptModule(hdr: HTMLElement, body: HTMLElement, data: Record<string, unknown>): void {
  hdr.innerHTML = `<span><strong>OPT // VOLATILITY SURFACE, SKEW &amp; BLACK-76 GREEKS (${escHtml(data.currency)})</strong></span>${renderMetaPill(data.meta)}`;
  const chain = asArr(data.chain).slice(0, 18);
  const surf = asArr(data.surface_points);
  const unavailable = data.status !== "READY" || chain.length === 0;

  const chainOiUsd = chain.reduce((acc, r) => acc + Number(r.open_interest ?? 0) * Number(data.underlying_forward_usd ?? 0), 0);
  const totalOiUsd = Number(data.total_options_oi_usd || 0) || chainOiUsd;

  body.innerHTML = `
    <div class="term-grid-4">
      <div class="term-box"><div class="term-box-title">30D ATM IV VS REALIZED VOL</div><div class="kpi-big">${fmtPct(data.atm_iv_pct, 1)} vs ${fmtPct(data.realized_vol_30d_pct, 1)}</div><div class="term-muted">7D RV: ${fmtPct(data.realized_vol_7d_pct, 1)} • P/C OI: ${Number(data.put_call_oi_ratio ?? 0).toFixed(2)}</div></div>
      <div class="term-box"><div class="term-box-title">CALL WALL / PUT WALL</div><div class="kpi-big">$${fmtPx(data.call_wall_usd)} / $${fmtPx(data.put_wall_usd)}</div><div class="term-muted">5-Venue Listed Options OI</div></div>
      <div class="term-box"><div class="term-box-title">ZERO GAMMA LEVEL</div><div class="kpi-big">$${fmtPx(data.zero_gamma_usd)}</div><div class="term-muted">25d Skew: ${Number(data.skew_25d_rr_pct ?? 0).toFixed(2)} pp</div></div>
      <div class="term-box"><div class="term-box-title">TOTAL OPTIONS OI</div><div class="kpi-big">${totalOiUsd > 0 ? fmtUsdCompact(totalOiUsd) : escHtml(data.status)}</div><div class="term-muted">5-Venue Listed Options</div></div>
    </div>
    ${
      unavailable
        ? `<div class="term-box"><div class="term-box-title">HONEST AVAILABILITY NOTICE (ZERO FABRICATED OPTIONS QUOTES)</div><p class="term-muted">${escHtml(data.reason)}</p></div>`
        : `<div class="term-box"><div class="term-box-title">IMPLIED VOLATILITY SMILE &amp; TERM SURFACE</div><canvas id="opt-surf-canvas" class="viz-canvas"></canvas></div>
           <div class="term-box"><div class="term-box-title">BLACK-76 OPTIONS CHAIN &amp; GREEKS</div>
           <table class="term-table"><thead><tr><th>INSTRUMENT</th><th>TYPE</th><th class="num">STRIKE</th><th class="num">DTE</th><th class="num">MARK IV</th><th class="num">DELTA</th><th class="num">GAMMA</th><th class="num">VEGA</th><th class="num">OI</th></tr></thead><tbody>
             ${chain.map((r) => `<tr><td>${escHtml(r.instrument)}</td><td>${escHtml(r.type)}</td><td class="num">$${fmtPx(r.strike)}</td><td class="num">${Number(r.dte_days ?? 0).toFixed(1)}d</td><td class="num">${fmtPct(r.mark_iv_pct, 1)}</td><td class="num">${Number(r.delta ?? 0).toFixed(3)}</td><td class="num">${Number(r.gamma ?? 0).toFixed(5)}</td><td class="num">${Number(r.vega_1pct ?? 0).toFixed(2)}</td><td class="num">${Number(r.open_interest ?? 0).toFixed(1)}</td></tr>`).join("")}
           </tbody></table></div>`
    }
  `;

  const canvas = body.querySelector<HTMLCanvasElement>("#opt-surf-canvas");
  if (!canvas || surf.length === 0) return;
  const p = prepCanvas(canvas, 240);
  if (!p) return;
  const { ctx, w, h } = p;
  const tk = readThemeTokens();
  ctx.fillStyle = tk.bgCanvas;
  ctx.fillRect(0, 0, w, h);

  const sortedSurf = surf.slice().sort((a, b) => Number(a.strike) - Number(b.strike));
  const strikes = sortedSurf.map((s) => Number(s.strike));
  const ivs = sortedSurf.map((s) => Number(s.iv_pct));
  const minK = Math.min(...strikes);
  const maxK = Math.max(...strikes);
  const minIv = Math.max(0, Math.min(...ivs) - 5);
  const maxIv = Math.max(...ivs) + 5;
  const padL = 46;
  const padR = 24;
  const padT = 22;
  const padB = 26;
  const xOf = (k: number): number => padL + ((k - minK) / Math.max(maxK - minK, 1)) * (w - padL - padR);
  const yOf = (iv: number): number => h - padB - ((iv - minIv) / Math.max(maxIv - minIv, 1)) * (h - padT - padB);

  // Horizontal IV grid
  ctx.strokeStyle = tk.borderSubtle;
  ctx.font = "10px monospace";
  for (let g = 0; g <= 3; g++) {
    const ivVal = minIv + (g / 3) * (maxIv - minIv);
    const gy = yOf(ivVal);
    ctx.beginPath();
    ctx.moveTo(padL, gy);
    ctx.lineTo(w - padR, gy);
    ctx.stroke();
    ctx.fillStyle = tk.inkMuted;
    ctx.fillText(`${ivVal.toFixed(0)}%`, 6, gy + 3);
  }

  // Vertical markers: Put Wall, Spot, Zero Gamma, Call Wall
  const markers: [string, number, string][] = [
    ["PUT WALL", Number(data.put_wall_usd || 0), tk.signalSell],
    ["SPOT", Number(data.underlying_forward_usd || 0), tk.inkPrimary],
    ["ZERO-Γ", Number(data.zero_gamma_usd || 0), tk.accentGold],
    ["CALL WALL", Number(data.call_wall_usd || 0), tk.signalBuy],
  ];
  markers.forEach(([lbl, kVal, col]) => {
    if (kVal < minK || kVal > maxK) return;
    const mx = xOf(kVal);
    ctx.save();
    ctx.setLineDash([4, 3]);
    ctx.strokeStyle = col;
    ctx.beginPath();
    ctx.moveTo(mx, padT);
    ctx.lineTo(mx, h - padB);
    ctx.stroke();
    ctx.fillStyle = col;
    ctx.fillText(lbl, Math.max(padL, mx - 20), 14);
    ctx.restore();
  });

  // Average IV per strike per option type (eliminates multi-DTE sawtooth zigzag)
  const buildSmoothCurve = (optType: string): { strike: number; iv: number }[] => {
    const byStrike = new Map<number, { sum: number; count: number }>();
    sortedSurf.forEach((s) => {
      if (String(s.type) !== optType) return;
      const k = Number(s.strike);
      const iv = Number(s.iv_pct);
      if (!Number.isFinite(k) || !Number.isFinite(iv) || iv <= 0) return;
      const cur = byStrike.get(k) || { sum: 0, count: 0 };
      cur.sum += iv;
      cur.count += 1;
      byStrike.set(k, cur);
    });
    return Array.from(byStrike.entries())
      .map(([strike, v]) => ({ strike, iv: v.sum / v.count }))
      .sort((a, b) => a.strike - b.strike);
  };

  for (const [optType, col] of [
    ["PUT", tk.accentBtc],
    ["CALL", tk.signalBuy],
  ] as const) {
    const sub = buildSmoothCurve(optType);
    if (sub.length < 2) continue;
    ctx.strokeStyle = col;
    ctx.lineWidth = 2;
    ctx.beginPath();
    sub.forEach((pt, idx) => {
      const px = xOf(pt.strike);
      const py = yOf(pt.iv);
      if (idx === 0) ctx.moveTo(px, py);
      else ctx.lineTo(px, py);
    });
    ctx.stroke();
    sub.forEach((pt) => {
      ctx.beginPath();
      ctx.arc(xOf(pt.strike), yOf(pt.iv), 3, 0, Math.PI * 2);
      ctx.fillStyle = col;
      ctx.fill();
    });
  }
  ctx.fillStyle = tk.signalBuy;
  ctx.fillText("● CALL IV", w - padR - 130, 14);
  ctx.fillStyle = tk.accentBtc;
  ctx.fillText("● PUT IV", w - padR - 62, 14);
  ctx.fillStyle = tk.inkMuted;
  ctx.fillText(`$${fmtPx(minK)}`, padL, h - 8);
  ctx.fillText(`$${fmtPx((minK + maxK) / 2)}`, w / 2 - 24, h - 8);
  ctx.fillText(`$${fmtPx(maxK)}`, w - padR - 54, h - 8);
}

// ---------------------------------------------------------------------------
// 6. XVEN — Cross-Exchange Deviation, Execution Cost & Venue Health
// ---------------------------------------------------------------------------
export function renderXvenModule(hdr: HTMLElement, body: HTMLElement, data: Record<string, unknown>): void {
  hdr.innerHTML = `<span><strong>XVEN // CROSS-EXCHANGE QUOTES, EXECUTION COST &amp; PROVIDER HEALTH (${escHtml(data.instrument)})</strong></span>${renderMetaPill(data.meta)}`;
  const venues = asArr(data.venues);
  const cost = asRec(data.execution_cost_estimate);
  const health = asArr(data.venue_health);

  body.innerHTML = `
    <div class="term-grid-3">
      <div class="term-box"><div class="term-box-title">REFERENCE MID PRICE</div><div class="kpi-big">$${fmtPx(data.reference_mid_usd)}</div><div class="term-muted">${venues.length} live venue(s) responding</div></div>
      <div class="term-box"><div class="term-box-title">EST. $10K EXECUTION COST</div><div class="kpi-big">${Number(cost.total_estimated_cost_bps ?? 0).toFixed(2)} bps</div><div class="term-muted">L2 Slip ${Number(cost.l2_slippage_bps ?? 0).toFixed(2)} + Taker ${Number(cost.taker_fee_bps ?? 0).toFixed(1)} + Builder ${Number(cost.builder_fee_bps ?? 0).toFixed(1)} bps</div></div>
      <div class="term-box"><div class="term-box-title">ARBITRAGE REALISM CAVEAT</div><div class="term-muted" style="font-size:10px">${escHtml(cost.caveat)}</div></div>
    </div>
    <div class="term-box">
      <div class="term-box-title">LIVE SYNCHRONIZED MULTI-EXCHANGE QUOTES &amp; ±2% DEPTH</div>
      <table class="term-table"><thead><tr><th>VENUE</th><th>TYPE</th><th>QUOTE</th><th class="num">BID</th><th class="num">ASK</th><th class="num">SPREAD BPS</th><th class="num">DEV BPS</th><th class="num">24H VOL</th><th class="num">±2% DEPTH</th></tr></thead><tbody>
        ${venues.map((v) => `<tr><td><strong>${escHtml(v.venue)}</strong></td><td>${escHtml(v.instrument_type)}</td><td>${escHtml(v.quote_ccy)}</td><td class="num">$${fmtPx(v.bid)}</td><td class="num">$${fmtPx(v.ask)}</td><td class="num">${Number(v.spread_bps ?? 0).toFixed(2)}</td><td class="num ${Number(v.deviation_bps ?? 0) >= 0 ? "pos-txt" : "neg-txt"}">${Number(v.deviation_bps ?? 0).toFixed(2)}</td><td class="num">${v.volume_24h_usd ? fmtUsdCompact(v.volume_24h_usd) : "—"}</td><td class="num">${v.depth_plus2_usd ? fmtUsdCompact(Number(v.depth_plus2_usd) + Number(v.depth_minus2_usd || 0)) : "L2 Direct"}</td></tr>`).join("")}
      </tbody></table>
    </div>
    <div class="term-box">
      <div class="term-box-title">PROVIDER NETWORK REACHABILITY DIAGNOSTICS</div>
      <table class="term-table"><thead><tr><th>PROVIDER</th><th>STATUS</th><th>DIAGNOSTIC DETAIL</th></tr></thead><tbody>
        ${health.map((h) => `<tr><td><strong>${escHtml(h.venue)}</strong></td><td><span class="term-badge ${h.status === "UNREACHABLE" ? "badge-warn" : "badge-buy"}">${escHtml(h.status)}</span></td><td class="term-muted">${escHtml(h.last_error || "Reachable / Nominal")}</td></tr>`).join("")}
      </tbody></table>
    </div>
  `;
}

// ---------------------------------------------------------------------------
// 7. CAP — Sector Rotation Zero-Line Chart, Chain TVL & Stablecoin Flows
// ---------------------------------------------------------------------------
export function renderCapModule(hdr: HTMLElement, body: HTMLElement, data: Record<string, unknown>): void {
  hdr.innerHTML = `<span><strong>CAP // SECTOR ROTATION, DEFILLAMA CHAIN TVL &amp; STABLECOIN MINT/BURN</strong></span>${renderMetaPill(data.meta)}`;
  const sectors = asArr(data.sectors);
  const chains = asArr(data.chains_tvl);
  const stables = asArr(data.stablecoins);

  body.innerHTML = `
    <div class="term-box">
      <div class="term-box-title">24H SECTOR ROTATION DIVERGING ZERO-LINE BAR CHART — ${escHtml(data.caveat)}</div>
      <canvas id="cap-sector-canvas" class="viz-canvas"></canvas>
    </div>
    <div class="term-grid-2">
      <div class="term-box">
        <div class="term-box-title">DEFILLAMA TOP CHAINS OBSERVABLE TVL</div>
        <table class="term-table"><thead><tr><th>CHAIN</th><th>SYM</th><th class="num">TVL (USD)</th></tr></thead><tbody>
          ${chains.map((c) => `<tr><td><strong>${escHtml(c.chain)}</strong></td><td>${escHtml(c.symbol)}</td><td class="num">${fmtUsdCompact(c.tvl_usd)}</td></tr>`).join("")}
        </tbody></table>
      </div>
      <div class="term-box">
        <div class="term-box-title">STABLECOIN SUPPLY &amp; OBSERVED NET MINT / BURN</div>
        <table class="term-table"><thead><tr><th>STABLE</th><th class="num">CIRCULATING</th><th class="num">24H MINT/BURN</th><th class="num">7D MINT/BURN</th></tr></thead><tbody>
          ${stables.map((s) => `<tr><td><strong>${escHtml(s.symbol)}</strong></td><td class="num">${fmtUsdCompact(s.circulating_usd)}</td><td class="num ${Number(s.net_mint_burn_24h_usd ?? 0) >= 0 ? "pos-txt" : "neg-txt"}">${fmtUsdCompact(s.net_mint_burn_24h_usd)}</td><td class="num ${Number(s.net_mint_burn_7d_usd ?? 0) >= 0 ? "pos-txt" : "neg-txt"}">${fmtUsdCompact(s.net_mint_burn_7d_usd)}</td></tr>`).join("")}
        </tbody></table>
      </div>
    </div>
  `;

  const canvas = body.querySelector<HTMLCanvasElement>("#cap-sector-canvas");
  if (!canvas || sectors.length === 0) return;
  const p = prepCanvas(canvas, 210);
  if (!p) return;
  const { ctx, w, h } = p;
  const tk = readThemeTokens();
  ctx.fillStyle = tk.bgCanvas;
  ctx.fillRect(0, 0, w, h);

  const labelW = Math.min(205, Math.floor(w * 0.34));
  const plotLeft = labelW + 12;
  const plotRight = w - 62;
  const midX = Math.floor((plotLeft + plotRight) / 2);
  const halfSpan = Math.max(40, Math.floor((plotRight - plotLeft) / 2) - 8);
  const maxAbs = Math.max(...sectors.map((s) => Math.abs(Number(s.avg_return_24h_pct || 0))), 1);
  const rowH = Math.min(34, (h - 20) / sectors.length);
  ctx.strokeStyle = tk.borderStrong;
  ctx.beginPath();
  ctx.moveTo(midX, 8);
  ctx.lineTo(midX, h - 8);
  ctx.stroke();

  sectors.forEach((s, i) => {
    const val = Number(s.avg_return_24h_pct || 0);
    const barW = Math.max(2, (Math.abs(val) / maxAbs) * halfSpan);
    const y = 12 + i * rowH;
    ctx.fillStyle = val >= 0 ? tk.signalBuy : tk.signalSell;
    ctx.fillRect(val >= 0 ? midX : midX - barW, y, barW, rowH - 8);
    ctx.fillStyle = tk.inkPrimary;
    ctx.font = "11px monospace";
    const lbl = `${String(s.sector)} (${fmtUsdCompact(s.traded_volume_24h_usd)})`;
    ctx.fillText(lbl, 10, y + rowH - 12, labelW - 14);
    ctx.fillStyle = val >= 0 ? tk.signalBuy : tk.signalSell;
    ctx.fillText(fmtPct(val), val >= 0 ? midX + barW + 6 : midX + 6, y + rowH - 12);
  });
}

// ---------------------------------------------------------------------------
// 8. WHALE & 9. RADAR
// ---------------------------------------------------------------------------
export function renderWhaleModule(hdr: HTMLElement, body: HTMLElement, data: Record<string, unknown>): void {
  hdr.innerHTML = `<span><strong>WHALE // 7-CEX $1M+ MARKET SWEEPS &amp; ON-CHAIN HYPERLIQUID WHALES (${escHtml(data.symbol)})</strong></span>${renderMetaPill(data.meta)}`;
  const fills = asArr(data.large_fills);
  const hlPos = asArr(data.hyperliquid_whale_positions);
  body.innerHTML = `
    <div class="term-grid-4">
      <div class="term-box"><div class="term-box-title">ON-CHAIN WHALES TRACKED</div><div class="kpi-big">${hlPos.length}</div><div class="term-muted">&gt;=$250K Hyperliquid Positions</div></div>
      <div class="term-box"><div class="term-box-title">LARGE BUY SWEEPS</div><div class="kpi-big pos-txt">${fmtUsdCompact(data.whale_buy_notional_usd)}</div></div>
      <div class="term-box"><div class="term-box-title">LARGE SELL SWEEPS</div><div class="kpi-big neg-txt">${fmtUsdCompact(data.whale_sell_notional_usd)}</div></div>
      <div class="term-box"><div class="term-box-title">NET WHALE AGGRESSOR</div><div class="kpi-big ${Number(data.net_whale_aggressor_usd ?? 0) >= 0 ? "pos-txt" : "neg-txt"}">${fmtUsdCompact(data.net_whale_aggressor_usd)}</div></div>
    </div>
    <div class="term-grid-2">
      <div class="term-box">
        <div class="term-box-title">LIVE $1M+ AGGRESSIVE CEX SWEEPS (${fills.length})</div>
        <table class="term-table term-table-compact"><thead><tr><th>SIDE</th><th class="num">PRICE</th><th class="num">SIZE</th><th class="num">NOTIONAL</th><th>EXCHANGE</th></tr></thead><tbody>
          ${fills.map((f) => `<tr><td class="${f.side === "BUY" ? "pos-txt" : "neg-txt"}">${escHtml(f.side)}</td><td class="num">$${fmtPx(f.price)}</td><td class="num">${Number(f.size ?? 0).toFixed(3)}</td><td class="num">${fmtUsdCompact(f.notional_usd)}</td><td>${escHtml(f.venue)}</td></tr>`).join("")}
        </tbody></table>
      </div>
      <div class="term-box">
        <div class="term-box-title">VERIFIED HYPERLIQUID WHALE WALLET POSITIONS (${escHtml(data.symbol)})</div>
        <table class="term-table term-table-compact"><thead><tr><th>WALLET</th><th class="num">SIZE</th><th class="num">ENTRY</th><th class="num">LIQ</th><th class="num">UPNL</th><th class="num">EQUITY</th></tr></thead><tbody>
          ${hlPos.map((p) => {
            const sz = Number(p.size ?? 0);
            const addr = String(p.address || "");
            return `<tr><td title="${escHtml(addr)}">${escHtml(addr.slice(0, 6))}…${escHtml(addr.slice(-3))}</td><td class="num ${sz >= 0 ? "pos-txt" : "neg-txt"}">${sz.toFixed(1)} (${Number(p.leverage ?? 1)}x)</td><td class="num">$${fmtPx(p.entry_px)}</td><td class="num">$${fmtPx(p.liq_px)}</td><td class="num ${Number(p.upnl_usd ?? 0) >= 0 ? "pos-txt" : "neg-txt"}">${fmtUsdCompact(p.upnl_usd)}</td><td class="num">${fmtUsdCompact(p.equity_usd)}</td></tr>`;
          }).join("") || `<tr><td colspan="6" class="term-muted">No open &gt;$250k whale positions on ${escHtml(data.symbol)}.</td></tr>`}
        </tbody></table>
      </div>
    </div>
  `;
}

export function renderRadarModule(hdr: HTMLElement, body: HTMLElement, data: Record<string, unknown>): void {
  hdr.innerHTML = `<span><strong>RADAR // SANITIZED MULTI-SOURCE NEWS &amp; TRADINGVIEW RE-ANALYSIS</strong></span>${renderMetaPill(data.meta)}`;
  const items = asArr(data.items);
  const tvEng = asRec(data.tv_radar_engine);
  const tvActive = tvEng.enabled !== false;
  body.innerHTML = `
    <div class="term-grid-4">
      <div class="term-box"><div class="term-box-title">DEDUPLICATED CLUSTERS</div><div class="kpi-big">${Number(data.total_clusters ?? 0)}</div></div>
      <div class="term-box"><div class="term-box-title">QUARANTINED INJECTIONS</div><div class="kpi-big">${Number(data.quarantined_prompt_injections ?? 0)}</div><div class="term-muted">Prompt-injection &amp; script sanitizer active</div></div>
      <div class="term-box"><div class="term-box-title">TRADINGVIEW RE-ANALYSIS</div><div class="kpi-big ${tvActive ? "pos-txt" : "term-muted"}">${tvActive ? "ACTIVE" : "OFF"}</div><div class="term-muted">${Number(tvEng.tv_ideas_detected ?? 0)} TV ideas • ${Number(tvEng.tv_directional_setups ?? 0)} directional setups</div></div>
      <div class="term-box"><div class="term-box-title">AUTO-ENTRY GATE</div><div class="term-muted">${escHtml(tvEng.confirmation_rule || "MERIDIX 9-Factor + SMC/AMT (>=3 pillars) + Smart Capital Gate")}</div></div>
    </div>
    <div class="term-box">
      <div class="term-box-title">VERIFIED HEADLINE CLUSTERS &amp; TRADINGVIEW SETUP EXTRACTION</div>
      <table class="term-table"><thead><tr><th>PUBLISHED UTC</th><th>HEADLINE</th><th>SOURCE</th><th>ASSETS</th><th>TV SETUP / BIAS</th><th class="num">REPOSTS</th></tr></thead><tbody>
        ${items.map((it) => {
          const rawUrl = String(it.url || "");
          const safeLink = rawUrl.startsWith("https://") || rawUrl.startsWith("http://") ? `<a href="${escHtml(rawUrl)}" target="_blank" rel="noopener noreferrer" style="color:var(--ink-primary)">${escHtml(it.headline)}</a>` : escHtml(it.headline);
          const tv = it.tv_setup ? asRec(it.tv_setup) : null;
          let tvCell = `<span class="term-muted">—</span>`;
          if (tv) {
            const bias = String(tv.bias || "NEUTRAL");
            const cls = bias === "BUY" ? "pos-txt" : (bias === "SELL" ? "neg-txt" : (bias === "BREAKOUT_WAIT" ? "warn-txt" : "term-muted"));
            const lvls: string[] = [];
            if (tv.buy_above) lvls.push(`Buy > ${fmtPx(tv.buy_above)}`);
            if (tv.sell_below) lvls.push(`Sell < ${fmtPx(tv.sell_below)}`);
            if (tv.tv_entry && !tv.buy_above && !tv.sell_below) lvls.push(`Trig ${fmtPx(tv.tv_entry)}`);
            if (tv.tv_stop_loss) lvls.push(`SL ${fmtPx(tv.tv_stop_loss)}`);
            if (tv.tv_take_profit) lvls.push(`TP ${fmtPx(tv.tv_take_profit)}`);
            if (tv.tv_rr_ratio) lvls.push(`${Number(tv.tv_rr_ratio).toFixed(2)}R`);
            tvCell = `<strong class="${cls}">TV ${escHtml(bias)}</strong>${tv.symbol ? ` (${escHtml(tv.symbol)})` : ""}${lvls.length ? `<div class="term-muted">${escHtml(lvls.join(" • "))}</div>` : ""}`;
          }
          return `<tr><td class="term-muted">${escHtml(String(it.published_at_utc || "").slice(11, 19))}Z</td><td>${safeLink}</td><td>${escHtml(it.primary_source)}</td><td>${escHtml((it.affected_symbols as string[] | undefined)?.join(", ") || "MACRO")}</td><td>${tvCell}</td><td class="num">${Number(it.repost_count ?? 1)}</td></tr>`;
        }).join("")}
      </tbody></table>
    </div>
  `;
}

// ---------------------------------------------------------------------------
// 10. MEM — Point-in-Time Historical Similarity Engine
// ---------------------------------------------------------------------------
export function renderMemModule(hdr: HTMLElement, body: HTMLElement, data: Record<string, unknown>): void {
  const sim = asRec(data.similarity);
  const cases = asArr(sim.cases);
  hdr.innerHTML = `<span><strong>MEM // POINT-IN-TIME HISTORICAL PATTERN SIMILARITY (${escHtml(data.instrument)})</strong></span>${renderMetaPill(data.meta)}`;

  body.innerHTML = `
    <div class="term-grid-4">
      <div class="term-box"><div class="term-box-title">TOP SIMILARITY MATCH</div><div class="kpi-big pos-txt">${fmtPct(sim.top_similarity_score_pct, 1).replace("+", "")}</div><div class="term-muted">${Number(sim.comparable_events ?? 0)} non-overlapping PIT analogs</div></div>
      <div class="term-box"><div class="term-box-title">POSITIVE 4H ANALOG RATE</div><div class="kpi-big">${fmtPct(sim.positive_4h_rate_pct, 1).replace("+", "")}</div><div class="term-muted">vs Base Rate: ${fmtPct(sim.base_rate_positive_4h_pct, 1).replace("+", "")}</div></div>
      <div class="term-box"><div class="term-box-title">MEDIAN 4H / 24H RETURN</div><div class="kpi-big">${fmtPct(sim.median_4h_return_pct)} / ${fmtPct(sim.median_24h_return_pct)}</div></div>
      <div class="term-box"><div class="term-box-title">MEDIAN 4H ADVERSE EXCURSION</div><div class="kpi-big neg-txt">${fmtPct(sim.median_adverse_excursion_pct)}</div></div>
    </div>
    <div class="term-box">
      <div class="term-box-title">COMPARABLE HISTORICAL PIT MARKET STATES — ${escHtml(sim.caveat)}</div>
      <table class="term-table"><thead><tr><th>HISTORICAL TIMESTAMP (UTC)</th><th class="num">SIMILARITY</th><th class="num">PRICE AT EVENT</th><th class="num">FORWARD +4H</th><th class="num">FORWARD +24H</th><th class="num">4H MAE</th></tr></thead><tbody>
        ${cases.map((c) => `<tr><td>${escHtml(c.timestamp_utc)}</td><td class="num"><strong>${Number(c.similarity_pct ?? 0).toFixed(1)}%</strong></td><td class="num">$${fmtPx(c.price_at_event)}</td><td class="num ${Number(c.ret_4h_pct ?? 0) >= 0 ? "pos-txt" : "neg-txt"}">${fmtPct(c.ret_4h_pct)}</td><td class="num ${Number(c.ret_24h_pct ?? 0) >= 0 ? "pos-txt" : "neg-txt"}">${fmtPct(c.ret_24h_pct)}</td><td class="num neg-txt">${fmtPct(c.adverse_excursion_4h_pct)}</td></tr>`).join("")}
      </tbody></table>
    </div>
  `;
}

// ---------------------------------------------------------------------------
// 11. REGIME — Causal Hysteresis Regime Classifier
// ---------------------------------------------------------------------------
export function renderRegimeModule(hdr: HTMLElement, body: HTMLElement, data: Record<string, unknown>): void {
  const feat = asRec(data.features);
  const compat = asArr(data.strategy_compatibility);
  const timeline = asArr(data.timeline);
  hdr.innerHTML = `<span><strong>REGIME // CAUSAL HYSTERESIS REGIME INTELLIGENCE (${escHtml(data.instrument)})</strong></span>${renderMetaPill(data.meta)}`;

  body.innerHTML = `
    <div class="term-grid-4">
      <div class="term-box"><div class="term-box-title">PRIMARY REGIME</div><div class="kpi-big">${escHtml(data.primary_regime)}</div><div class="term-muted">Confidence: ${(Number(data.confidence ?? 0) * 100).toFixed(0)}%</div></div>
      <div class="term-box"><div class="term-box-title">ADX(14) &amp; KER(20)</div><div class="kpi-big">${Number(feat.adx_14 ?? 0).toFixed(1)} / ${Number(feat.ker_20 ?? 0).toFixed(3)}</div></div>
      <div class="term-box"><div class="term-box-title">CHOPPINESS(14)</div><div class="kpi-big">${Number(feat.choppiness_14 ?? 0).toFixed(1)}</div></div>
      <div class="term-box"><div class="term-box-title">ATR EXPANSION RATIO</div><div class="kpi-big">${Number(feat.atr_expansion_ratio ?? 0).toFixed(2)}x</div></div>
    </div>
    <div class="term-box">
      <div class="term-box-title">90-BAR CAUSAL REGIME STATE TIMELINE (3-BAR HYSTERESIS DWELL)</div>
      <canvas id="regime-tl-canvas" class="viz-canvas"></canvas>
    </div>
    <div class="term-box">
      <div class="term-box-title">STRATEGY COMPATIBILITY MATRIX</div>
      <table class="term-table"><thead><tr><th>STRATEGY</th><th>ELIGIBLE</th><th class="num">MAX SLOTS</th><th>RATIONALE</th></tr></thead><tbody>
        ${compat.map((s) => `<tr><td><strong>${escHtml(s.strategy)}</strong></td><td><span class="term-badge ${s.eligible ? "badge-buy" : "badge-sell"}">${s.eligible ? "ELIGIBLE" : "GATED"}</span></td><td class="num">${Number(s.max_slots ?? 0)}</td><td class="term-muted">${escHtml(s.rationale)}</td></tr>`).join("")}
      </tbody></table>
    </div>
  `;

  const canvas = body.querySelector<HTMLCanvasElement>("#regime-tl-canvas");
  if (!canvas || timeline.length === 0) return;
  const p = prepCanvas(canvas, 140);
  if (!p) return;
  const { ctx, w, h } = p;
  const tk = readThemeTokens();
  ctx.fillStyle = tk.bgCanvas;
  ctx.fillRect(0, 0, w, h);
  const segW = (w - 20) / timeline.length;
  timeline.forEach((pt, i) => {
    const reg = String(pt.regime);
    ctx.fillStyle = reg === "TRENDING_UP" ? tk.signalBuy : reg === "TRENDING_DOWN" ? tk.signalSell : reg === "HIGH_VOLATILITY" ? tk.signalWarn : tk.accentBtc;
    ctx.globalAlpha = 0.55;
    ctx.fillRect(10 + i * segW, 14, Math.max(1, segW), h - 42);
    ctx.globalAlpha = 1;
  });
  const legItems: [string, string][] = [
    ["TRENDING_UP", tk.signalBuy],
    ["TRENDING_DOWN", tk.signalSell],
    ["RANGE_BOUND", tk.accentBtc],
    ["HIGH_VOLATILITY", tk.signalWarn],
  ];
  let lx = 12;
  ctx.font = "10px monospace";
  legItems.forEach(([label, col]) => {
    ctx.fillStyle = col;
    ctx.fillRect(lx, h - 18, 9, 9);
    ctx.fillStyle = tk.inkPrimary;
    ctx.fillText(label, lx + 13, h - 10);
    lx += label.length * 6.5 + 28;
  });
}

// ---------------------------------------------------------------------------
// 12. FUND & 13. LAB
// ---------------------------------------------------------------------------
export function renderFundModule(hdr: HTMLElement, body: HTMLElement, data: Record<string, unknown>): void {
  const d = asRec(data.dossier);
  const cats = asArr(data.catalysts);
  hdr.innerHTML = `<span><strong>FUND // TOKENOMICS DOSSIER &amp; CONFIRMED CATALYST CALENDAR (${escHtml(d.symbol)})</strong></span>${renderMetaPill(data.meta)}`;

  body.innerHTML = `
    <div class="term-grid-4">
      <div class="term-box"><div class="term-box-title">MARKET CAP</div><div class="kpi-big">${d.market_cap_usd ? fmtUsdCompact(d.market_cap_usd) : "UNAVAILABLE"}</div></div>
      <div class="term-box"><div class="term-box-title">FULLY DILUTED (FDV)</div><div class="kpi-big">${d.fdv_usd ? fmtUsdCompact(d.fdv_usd) : "NULL (DYNAMIC SUPPLY)"}</div></div>
      <div class="term-box"><div class="term-box-title">CIRCULATING / MAX SUPPLY</div><div class="kpi-big" style="font-size:14px">${d.circulating_supply ? Number(d.circulating_supply).toLocaleString() : "—"} / ${d.max_supply ? Number(d.max_supply).toLocaleString() : "∞"}</div></div>
      <div class="term-box"><div class="term-box-title">OBSERVED CHAIN TVL</div><div class="kpi-big">${d.chain_tvl_usd ? fmtUsdCompact(d.chain_tvl_usd) : "N/A"}</div></div>
    </div>
    <div class="term-box"><div class="term-box-title">SUPPLY METHODOLOGY</div><div class="term-muted">${escHtml(d.supply_methodology)}</div></div>
    <div class="term-box">
      <div class="term-box-title">CONFIRMED MACRO &amp; DERIVATIVES SCHEDULE (UTC)</div>
      <table class="term-table"><thead><tr><th>DATE UTC</th><th>SCOPE</th><th>EVENT</th><th>STATUS</th><th>SOURCE</th></tr></thead><tbody>
        ${cats.map((c) => `<tr><td>${escHtml(c.date_utc)}</td><td>${escHtml(c.asset)}</td><td><strong>${escHtml(c.event)}</strong></td><td><span class="term-badge badge-buy">${escHtml(c.status)}</span></td><td>${escHtml(c.source)}</td></tr>`).join("")}
      </tbody></table>
    </div>
  `;
}

export function renderLabModule(hdr: HTMLElement, body: HTMLElement, data: Record<string, unknown>): void {
  const stages = asArr(data.pipeline_stages);
  const exps = asArr(data.experiments);
  hdr.innerHTML = `<span><strong>LAB // AUTONOMOUS QUANTITATIVE RESEARCH &amp; WALK-FORWARD BENCHMARK REGISTRY</strong></span>${renderMetaPill(data.meta)}`;

  body.innerHTML = `
    <div class="term-grid-4">
      ${stages.slice(0, 4).map((s) => `<div class="term-box"><div class="term-box-title">STAGE ${escHtml(s.step)} // ${escHtml(s.name)}</div><div class="term-muted">${escHtml(s.desc)}</div></div>`).join("")}
    </div>
    <div class="term-box">
      <div class="term-box-title">CHRONOLOGICAL OUT-OF-SAMPLE EXPERIMENTS VS BUY-AND-HOLD &amp; 2X COST STRESS</div>
      <table class="term-table"><thead><tr><th>STRATEGY ID</th><th>STAGE</th><th>UNIVERSE</th><th class="num">NET RETURN</th><th class="num">BUY &amp; HOLD</th><th class="num">PF</th><th class="num">SHARPE</th><th class="num">MAX DD</th><th class="num">2X COST STRESS</th></tr></thead><tbody>
        ${exps.map((e) => `<tr><td><strong>${escHtml(e.strategy_id)}</strong></td><td><span class="term-badge ${String(e.stage).includes("REJECTED") ? "badge-sell" : "badge-buy"}">${escHtml(e.stage)}</span></td><td>${escHtml(e.universe)}</td><td class="num ${Number(e.net_return_pct ?? 0) >= 0 ? "pos-txt" : "neg-txt"}">${fmtPct(e.net_return_pct)}</td><td class="num">${fmtPct(e.buy_and_hold_pct)}</td><td class="num">${Number(e.profit_factor ?? 0).toFixed(2)}</td><td class="num">${Number(e.sharpe ?? 0).toFixed(2)}</td><td class="num neg-txt">${fmtPct(e.max_dd_pct)}</td><td class="num">${fmtPct(e.stress_2x_cost_return_pct)}</td></tr>`).join("")}
      </tbody></table>
    </div>
  `;
}

// ---------------------------------------------------------------------------
// 14. ORACLE — Calibrated Empirical Quantile Forecast Fan
// ---------------------------------------------------------------------------
export function renderOracleModule(hdr: HTMLElement, body: HTMLElement, data: Record<string, unknown>): void {
  const probs = asRec(data.probabilities);
  const evalObj = asRec(data.holdout_evaluation);
  const fan = asArr(data.fan);
  const tail = Array.isArray(data.history_tail) ? (data.history_tail as number[]) : [];
  const bull = Number(probs.bullish ?? 0) * 100;
  const neut = Number(probs.neutral ?? 0) * 100;
  const bear = Number(probs.bearish ?? 0) * 100;

  hdr.innerHTML = `<span><strong>ORACLE // CALIBRATED QUANTILE FORECAST DISTRIBUTION (${escHtml(data.instrument)} ${escHtml(data.timeframe)})</strong></span>${renderMetaPill(data.meta)}`;

  body.innerHTML = `
    <div class="term-grid-4">
      <div class="term-box"><div class="term-box-title">MODEL STATUS</div><div class="kpi-big">${escHtml(data.status)}</div><div class="term-muted">${escHtml(data.model_id)} (+${Number(data.horizon_bars ?? 4)} bars)</div></div>
      <div class="term-box"><div class="term-box-title">DIRECTIONAL PROBS</div><div style="font-family:var(--font-mono);font-size:12px"><span class="pos-txt">BULL ${bull.toFixed(1)}%</span> • NEUT ${neut.toFixed(1)}% • <span class="neg-txt">BEAR ${bear.toFixed(1)}%</span></div><div class="prob-bar-track"><div class="prob-seg-bull" style="width:${bull}%"></div><div class="prob-seg-neut" style="width:${neut}%"></div><div class="prob-seg-bear" style="width:${bear}%"></div></div></div>
      <div class="term-box"><div class="term-box-title">HOLDOUT BRIER SCORE</div><div class="kpi-big">${Number(evalObj.brier_score_model ?? 0).toFixed(4)}</div><div class="term-muted">Naive Baseline: ${Number(evalObj.brier_score_naive_baseline ?? 0).toFixed(4)} (Lower=Better)</div></div>
      <div class="term-box"><div class="term-box-title">STEP +4 MEDIAN (Q50)</div><div class="kpi-big">$${fan.length ? fmtPx(fan[fan.length - 1].q50_price) : "ABSTAIN"}</div></div>
    </div>
    <div class="term-box">
      <div class="term-box-title">HISTORICAL TAIL + EMPIRICAL Q10 / Q25 / Q50 / Q75 / Q90 FORECAST FAN</div>
      <canvas id="oracle-fan-canvas" class="viz-canvas"></canvas>
    </div>
  `;

  const canvas = body.querySelector<HTMLCanvasElement>("#oracle-fan-canvas");
  if (!canvas || tail.length < 4 || fan.length === 0) return;
  const p = prepCanvas(canvas, 260);
  if (!p) return;
  const { ctx, w, h } = p;
  const tk = readThemeTokens();
  ctx.fillStyle = tk.bgCanvas;
  ctx.fillRect(0, 0, w, h);

  const allVals = [...tail, ...fan.flatMap((f) => [Number(f.q10_price), Number(f.q90_price)])];
  const minP = Math.min(...allVals);
  const maxP = Math.max(...allVals);
  const span = Math.max(maxP - minP, 1);
  const totPts = tail.length + fan.length;
  const xOf = (i: number): number => 18 + (i / (totPts - 1)) * (w - 134);
  const yOf = (px: number): number => 16 + ((maxP - px) / span) * (h - 32);

  const anchorIdx = tail.length - 1;
  const anchorPx = tail[anchorIdx];

  // Vertical dotted "Now" divider (AXON p.12 reference style)
  ctx.save();
  ctx.setLineDash([3, 3]);
  ctx.strokeStyle = tk.borderStrong;
  ctx.lineWidth = 1.2;
  ctx.beginPath();
  ctx.moveTo(xOf(anchorIdx), 14);
  ctx.lineTo(xOf(anchorIdx), h - 18);
  ctx.stroke();
  ctx.fillStyle = tk.inkSecondary;
  ctx.font = "10px monospace";
  ctx.fillText("Now", xOf(anchorIdx) - 10, h - 5);
  ctx.restore();

  // Outer q10-q90 emerald band (AXON p.12 reference style)
  ctx.beginPath();
  ctx.moveTo(xOf(anchorIdx), yOf(anchorPx));
  fan.forEach((f, i) => ctx.lineTo(xOf(anchorIdx + 1 + i), yOf(Number(f.q90_price))));
  for (let i = fan.length - 1; i >= 0; i--) {
    ctx.lineTo(xOf(anchorIdx + 1 + i), yOf(Number(fan[i].q10_price)));
  }
  ctx.closePath();
  ctx.fillStyle = tk.signalBuy;
  ctx.globalAlpha = 0.14;
  ctx.fill();

  // Inner q25-q75 emerald band
  ctx.beginPath();
  ctx.moveTo(xOf(anchorIdx), yOf(anchorPx));
  fan.forEach((f, i) => ctx.lineTo(xOf(anchorIdx + 1 + i), yOf(Number(f.q75_price))));
  for (let i = fan.length - 1; i >= 0; i--) {
    ctx.lineTo(xOf(anchorIdx + 1 + i), yOf(Number(fan[i].q25_price)));
  }
  ctx.closePath();
  ctx.globalAlpha = 0.30;
  ctx.fill();
  ctx.globalAlpha = 1;

  // History line
  ctx.strokeStyle = tk.inkPrimary;
  ctx.lineWidth = 1.8;
  ctx.beginPath();
  tail.forEach((px, i) => {
    if (i === 0) ctx.moveTo(xOf(i), yOf(px));
    else ctx.lineTo(xOf(i), yOf(px));
  });
  ctx.stroke();

  // q50 median emerald dashed line
  ctx.save();
  ctx.setLineDash([5, 4]);
  ctx.strokeStyle = tk.signalBuy;
  ctx.lineWidth = 2;
  ctx.beginPath();
  ctx.moveTo(xOf(anchorIdx), yOf(anchorPx));
  fan.forEach((f, i) => ctx.lineTo(xOf(anchorIdx + 1 + i), yOf(Number(f.q50_price))));
  ctx.stroke();
  ctx.restore();

  const lastF = fan[fan.length - 1];
  ctx.fillStyle = tk.accentGold;
  ctx.font = "10px monospace";
  ctx.fillText(`Q90 $${fmtPx(lastF.q90_price)}`, w - 112, yOf(Number(lastF.q90_price)));
  ctx.fillText(`Q50 $${fmtPx(lastF.q50_price)}`, w - 112, yOf(Number(lastF.q50_price)));
  ctx.fillText(`Q10 $${fmtPx(lastF.q10_price)}`, w - 112, yOf(Number(lastF.q10_price)));
}

// ---------------------------------------------------------------------------
// 15. ALPHA, 16. AGENT & 17. RISK
// ---------------------------------------------------------------------------
export function renderAlphaModule(
  hdr: HTMLElement,
  body: HTMLElement,
  data: Record<string, unknown>,
  onPrefillTicket: (sym: string, side: string, sl: number) => void
): void {
  const cands = asArr(data.candidates);
  const rejs = asArr(data.rejections);
  hdr.innerHTML = `<span><strong>ALPHA // DETERMINISTIC OPPORTUNITY RANKING QUEUE (INDEX 0–100, NOT WIN PROBABILITY)</strong></span>${renderMetaPill(data.meta)}`;

  body.innerHTML = `
    <div class="term-box">
      <div class="term-box-title">RANKED CANDIDATE SETUPS (${cands.length}) — CLICK [STAGE PAPER] TO PREFILL RISK-GATED TICKET</div>
      <table class="term-table"><thead><tr><th>RANK IDX</th><th>SYM</th><th>THESIS</th><th class="num">MARK PX</th><th class="num">INVALIDATION SL</th><th class="num">EST COST</th><th>SUPPORTING EVIDENCE</th><th>ACTION</th></tr></thead><tbody>
        ${cands.map((c) => {
          const idx = Math.max(0, Math.min(100, Number(c.ranking_index ?? 0)));
          const barColor = c.directional_thesis === "BEARISH" ? "var(--signal-sell)" : "var(--signal-buy)";
          return `<tr>
          <td style="min-width:118px">
            <div style="display:flex;justify-content:space-between;font-family:var(--font-mono);font-size:11px;font-weight:700;margin-bottom:3px"><span>${idx}/100</span></div>
            <div style="height:5px;background:var(--bg-canvas);border:1px solid var(--border-subtle);border-radius:2px;overflow:hidden"><div style="height:100%;width:${idx}%;background:${barColor}"></div></div>
          </td>
          <td><strong>${escHtml(c.symbol)}</strong></td>
          <td class="${c.directional_thesis === "BULLISH" ? "pos-txt" : c.directional_thesis === "BEARISH" ? "neg-txt" : ""}">${escHtml(c.directional_thesis)}</td>
          <td class="num">$${fmtPx(c.mark_price)}</td>
          <td class="num">$${fmtPx(c.invalidation_price)}</td>
          <td class="num">${Number(c.estimated_cost_bps ?? 0).toFixed(1)} bps</td>
          <td class="term-muted">${escHtml(((c.supporting_evidence as string[]) || []).join(" • "))}</td>
          <td><button type="button" class="term-btn" data-stage-sym="${escHtml(c.symbol)}" data-stage-side="${c.directional_thesis === "BEARISH" ? "SELL" : "BUY"}" data-stage-sl="${Number(c.invalidation_price ?? 0)}">Stage Paper</button></td>
        </tr>`;
        }).join("")}
      </tbody></table>
    </div>
    <div class="term-box">
      <div class="term-box-title">EXPLICIT REJECTION LOG (${rejs.length})</div>
      <div class="term-muted">${rejs.length ? rejs.map((r) => `${escHtml(r.symbol)}: ${escHtml(r.reason_code)} (${escHtml(r.detail)})`).join(" | ") : "0 instruments rejected on liquidity/spread thresholds in current scan."}</div>
    </div>
  `;

  body.querySelectorAll<HTMLButtonElement>("[data-stage-sym]").forEach((btn) => {
    btn.addEventListener("click", () => {
      onPrefillTicket(btn.dataset.stageSym || "BTC", btn.dataset.stageSide || "BUY", Number(btn.dataset.stageSl || 0));
    });
  });
}

export function renderAgentModule(
  hdr: HTMLElement,
  body: HTMLElement,
  data: Record<string, unknown>,
  onTogglePause: (agentId: string, nextPaused: boolean) => void
): void {
  const agents = asArr(data.agents);
  hdr.innerHTML = `<span><strong>9-AGENTS // MULTI-AGENT SPECIALIZED COMMAND CENTER (FOCUS: ${escHtml(data.focus_symbol)})</strong></span>${renderMetaPill(data.meta)}`;

  body.innerHTML = `
    <div class="term-grid-3">
      ${agents.map((a) => {
        const paused = Boolean(a.paused);
        return `<div class="agent-card">
          <div style="display:flex;justify-content:space-between;align-items:center">
            <strong>${escHtml(a.code)} // ${escHtml(a.name)}</strong>
            <span class="term-badge ${paused ? "badge-warn" : "badge-buy"}">${paused ? "PAUSED" : escHtml(a.status)}</span>
          </div>
          <div class="term-muted">${escHtml(a.responsibility)}</div>
          <div><strong>Observation:</strong> ${escHtml(a.last_observation)}</div>
          <div class="term-muted">Task: ${escHtml(a.last_completed_task)} • Latency: ${Number(a.last_latency_ms ?? 0).toFixed(1)}ms • Runs: ${Number(a.runs_count ?? 0)}</div>
          <div style="display:flex;justify-content:space-between;align-items:center;margin-top:4px">
            <span class="term-muted">Tools: ${escHtml(((a.allowed_tools as string[]) || []).join(", "))}</span>
            <button type="button" class="term-btn" data-toggle-agent="${escHtml(a.agent_id)}" data-next-paused="${paused ? "0" : "1"}">${paused ? "Resume" : "Pause"}</button>
          </div>
        </div>`;
      }).join("")}
    </div>
  `;

  body.querySelectorAll<HTMLButtonElement>("[data-toggle-agent]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const id = btn.dataset.toggleAgent;
      if (id) onTogglePause(id, btn.dataset.nextPaused === "1");
    });
  });
}

export interface RiskModuleHandlers {
  onOpenTicketTab: () => void;
  onSetRoutingMode: (mode: string) => Promise<Record<string, unknown>>;
  onConfigureDemo: (initialUsd: number, riskPct: number, riskProfile: string, resetLedger: boolean) => Promise<Record<string, unknown>>;
  onRunAutoCycle: () => Promise<void>;
}

export function renderRiskModule(
  hdr: HTMLElement,
  body: HTMLElement,
  paperData: Record<string, unknown>,
  aiBrief: Record<string, unknown>,
  handlers: RiskModuleHandlers
): void {
  const ks = asRec(paperData.kill_switch);
  const ap = asRec(paperData.autopilot);
  const routing = asRec(paperData.routing);
  const activeMode = String(routing.mode || "PAPER_DEMO");
  const mainnetUnlocked = Boolean(routing.mainnet_env_unlocked);
  const orders = asArr(paperData.orders);
  const factors = asArr(aiBrief.factor_matrix);
  const plan = asRec(aiBrief.trade_plan);
  const upnl = Number(paperData.unrealized_pnl_usd ?? 0);
  const rpnl = Number(paperData.realized_pnl_usd ?? 0);
  const netRet = Number(paperData.net_return_pct ?? 0);
  const maxDd = Number(paperData.max_drawdown_pct ?? 0);
  const initUsd = Number(paperData.initial_usd ?? 10000);
  const demoRiskPct = Number(paperData.demo_risk_pct ?? 1.0);
  const riskProfile = String(paperData.risk_profile || "FIXED");
  const closedCnt = Number(paperData.closed_trades_count ?? 0);
  const winCnt = Number(paperData.win_bep_count ?? 0);
  const lossCnt = Number(paperData.loss_count ?? 0);
  const winRate = paperData.win_bep_rate_pct != null ? `${Number(paperData.win_bep_rate_pct).toFixed(1)}%` : "N/A";
  const verdict = String(aiBrief.verdict || "SCANNING");
  const conv = Number(aiBrief.conviction_index ?? 0);
  const vCls = verdict.includes("LONG") ? "badge-buy" : verdict.includes("SHORT") || verdict.includes("HALT") ? "badge-sell" : "badge-warn";

  hdr.innerHTML = `<span><strong>EXEC · RISK // 3-TIER ROUTING, 30-DAY DEMO FORWARD-TEST &amp; 8-FACTOR OPENTRADE</strong></span>${renderMetaPill(paperData.meta)}`;

  body.innerHTML = `
    <div class="term-grid-4">
      <div class="term-box">
        <div class="term-box-title">24/7 KEYLESS AUTO-PILOT</div>
        <div class="kpi-big ${ap.enabled ? "pos-txt" : "neg-txt"}">${ap.enabled ? "ACTIVE (ON)" : "PAUSED"}</div>
        <div class="term-muted">Cycles: ${Number(ap.cycles_completed ?? 0)} • Fills: ${Number(ap.auto_orders_filled ?? 0)} • BEP: ${Number(ap.bep_locks_triggered ?? 0)}</div>
      </div>
      <div class="term-box">
        <div class="term-box-title">DEMO EQUITY &amp; 30D NET RETURN</div>
        <div class="kpi-big">$${Number(paperData.equity_usd ?? initUsd).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })} <span class="${netRet >= 0 ? "pos-txt" : "neg-txt"}" style="font-size:12px">(${fmtPct(netRet)})</span></div>
        <div class="term-muted">uPnL: <span class="${upnl >= 0 ? "pos-txt" : "neg-txt"}">${upnl >= 0 ? "+" : ""}$${upnl.toFixed(2)}</span> • rPnL: $${rpnl.toFixed(2)} • Peak: $${Number(paperData.peak_equity_usd ?? initUsd).toFixed(2)}</div>
      </div>
      <div class="term-box">
        <div class="term-box-title">30D FORWARD-TEST STATS</div>
        <div class="kpi-big">${winRate} <span class="term-muted" style="font-size:11px">WIN/BEP</span></div>
        <div class="term-muted">Closed: ${closedCnt} (W/BEP ${winCnt} / L ${lossCnt}) • Max DD: <span class="${maxDd > 0 ? "neg-txt" : ""}">${maxDd.toFixed(2)}%</span> • Slots: ${Number(paperData.open_positions_count ?? 0)}/6</div>
      </div>
      <div class="term-box">
        <div class="term-box-title">KILL-SWITCH &amp; QUICK ACTIONS</div>
        <div class="kpi-big ${ks.active ? "neg-txt" : "pos-txt"}">${ks.active ? "HALTED (ON)" : "NOMINAL (OFF)"}</div>
        <div style="display:flex;gap:6px;flex-wrap:wrap;margin-top:4px">
          <button type="button" class="term-btn term-btn-primary" id="risk-stage-open-ticket">Manual Ticket</button>
          <button type="button" class="term-btn" id="risk-run-auto-btn">Run 8-Factor Auto</button>
        </div>
      </div>
    </div>

    <div class="term-grid-2">
      <div class="term-box">
        <div class="term-box-title">3-TIER SAFE EXECUTION ROUTER (NON-CUSTODIAL WALLET BRIDGE)</div>
        <div style="display:flex;gap:6px;flex-wrap:wrap;margin-bottom:6px">
          <button type="button" class="term-btn ${activeMode === "PAPER_DEMO" ? "term-btn-primary" : ""}" data-exec-mode="PAPER_DEMO">1. PAPER DEMO (30D BACKTEST)</button>
          <button type="button" class="term-btn ${activeMode === "HYPERLIQUID_TESTNET" ? "term-btn-primary" : ""}" data-exec-mode="HYPERLIQUID_TESTNET">2. HYPERLIQUID TESTNET</button>
          <button type="button" class="term-btn ${activeMode === "HYPERLIQUID_MAINNET" ? "term-btn-danger" : ""}" data-exec-mode="HYPERLIQUID_MAINNET">3. MAINNET ${mainnetUnlocked ? "[UNLOCKED]" : "[HARD-LOCKED]"}</button>
        </div>
        <div id="exec-mode-feedback" class="term-muted">Active Routing: <strong>${escHtml(activeMode)}</strong> • Non-custodial wallet binding (EIP-712 ApproveAgent, no withdrawal rights): <a href="/onboarding" target="_blank" rel="noopener" style="color:var(--accent-gold);text-decoration:underline">Open Wallet Onboarding</a></div>
      </div>

      <div class="term-box">
        <div class="term-box-title">30-DAY DEMO CAPITAL CONFIG &amp; LEDGER EXPORT</div>
        <div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap;margin-bottom:6px">
          <button type="button" class="term-btn" data-demo-preset="250">$250</button>
          <button type="button" class="term-btn" data-demo-preset="1000">$1,000</button>
          <button type="button" class="term-btn" data-demo-preset="10000">$10,000</button>
          <label class="term-muted" for="demo-initial-usd">Capital $</label>
          <input id="demo-initial-usd" type="number" min="10" max="10000000" step="50" class="term-input" style="width:86px" value="${initUsd}" />
          <label class="term-muted" for="demo-risk-pct">Risk %</label>
          <input id="demo-risk-pct" type="number" min="0.25" max="16" step="0.25" class="term-input" style="width:58px" value="${demoRiskPct}" />
          <label class="term-muted" for="demo-risk-profile">Profile</label>
          <select id="demo-risk-profile" class="term-select">
            <option value="FIXED" ${riskProfile === "FIXED" ? "selected" : ""}>FIXED</option>
            <option value="V23_DYNAMIC" ${riskProfile === "V23_DYNAMIC" ? "selected" : ""}>V23 DYNAMIC (5-16%)</option>
          </select>
          <label class="term-muted" style="display:inline-flex;align-items:center;gap:4px"><input id="demo-reset-chk" type="checkbox" checked /> Reset</label>
          <button type="button" class="term-btn term-btn-primary" id="demo-apply-btn">Apply Demo</button>
          <a class="term-btn" href="/api/v1/terminal/paper/export-csv" download="meridix_demo_30d_ledger.csv">Export CSV</a>
        </div>
        <div id="demo-config-feedback" class="term-muted">Initial: $${initUsd.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })} • Risk/Trade: ${demoRiskPct.toFixed(1)}% (${escHtml(riskProfile)}) • 1H V23 ATR + Chandelier Runner active.</div>
      </div>
    </div>

    <div class="term-box">
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px;flex-wrap:wrap;gap:6px">
        <div class="term-box-title" style="margin:0">8-FACTOR + 9-AGENT OPENTRADE CONFLUENCE SCORECARD (${escHtml(aiBrief.symbol || "BTC")})</div>
        <div>
          <span class="term-badge ${vCls}">${escHtml(verdict)} • IDX ${conv}/100</span>
          <span class="term-muted" style="margin-left:8px">Entry $${fmtPx(plan.entry_price ?? aiBrief.mark_price)} • SL $${fmtPx(plan.stop_loss)} • BEP Trig $${fmtPx(plan.early_bep_trigger_035r)} • TP2 $${fmtPx(plan.take_profit_225r)}</span>
        </div>
      </div>
      <table class="term-table"><thead><tr><th>FACTOR</th><th>AGENT</th><th>BIAS</th><th class="num">SCORE</th><th>LIVE EVIDENCE COMPARED BEFORE OPENTRADE</th></tr></thead><tbody>
        ${factors.map((f) => {
          const sc = Number(f.score ?? 0);
          const b = String(f.bias || "NEUTRAL");
          const bCls = b === "BULL" ? "badge-buy" : b === "BEAR" ? "badge-sell" : "badge-warn";
          return `<tr><td><strong>${escHtml(f.factor)}</strong></td><td>${escHtml(f.agent)}</td><td><span class="term-badge ${bCls}">${escHtml(b)}</span></td><td class="num ${sc > 0 ? "pos-txt" : sc < 0 ? "neg-txt" : ""}">${sc > 0 ? "+" : ""}${sc}</td><td class="term-muted">${escHtml(f.evidence)}</td></tr>`;
        }).join("") || `<tr><td colspan="5" class="term-muted">Loading 8-factor institutional scorecard...</td></tr>`}
      </tbody></table>
    </div>

    <div class="term-box">
      <div class="term-box-title">LAST AUTONOMOUS DECISION // ${escHtml(ap.last_cycle_utc || "STANDBY")}</div>
      <div class="term-muted">${escHtml(ap.last_decision || "Awaiting cycle...")}</div>
    </div>

    <div class="term-box">
      <div class="term-box-title">PAPER ORDER &amp; RISK REJECTION AUDIT LOG (${orders.length})</div>
      <table class="term-table"><thead><tr><th>TIME UTC</th><th>CLOID</th><th>SYM</th><th>SIDE</th><th class="num">NOTIONAL</th><th class="num">FILL PX</th><th class="num">SL / BEP</th><th class="num">UPNL</th><th>STATUS</th><th>RATIONALE</th></tr></thead><tbody>
        ${orders.map((o) => {
          const oUpnl = o.unrealized_pnl_usd != null ? Number(o.unrealized_pnl_usd) : null;
          return `<tr><td class="term-muted">${escHtml(String(o.created_at || "").slice(11, 19))}Z</td><td>${escHtml(o.cloid)}</td><td><strong>${escHtml(o.symbol)}</strong></td><td class="${o.side === "BUY" ? "pos-txt" : "neg-txt"}">${escHtml(o.side)}</td><td class="num">${fmtUsdCompact(o.notional_usd)}</td><td class="num">$${fmtPx(o.fill_price)}</td><td class="num">$${fmtPx(o.stop_loss)}</td><td class="num ${oUpnl != null ? (oUpnl >= 0 ? "pos-txt" : "neg-txt") : ""}">${oUpnl != null ? `${oUpnl >= 0 ? "+" : ""}$${oUpnl.toFixed(2)}` : "—"}</td><td><span class="term-badge ${o.status === "REJECTED" || o.status === "CLOSED_SL" ? "badge-sell" : "badge-buy"}">${escHtml(o.status)}</span></td><td class="term-muted">${escHtml(o.rejection_code ? `${o.rejection_code}: ${o.rationale}` : o.rationale)}</td></tr>`;
        }).join("") || `<tr><td colspan="10" class="term-muted">No paper orders yet. Auto-Pilot scans every 20s or click [Run 8-Factor Auto].</td></tr>`}
      </tbody></table>
    </div>
  `;

  body.querySelector("#risk-stage-open-ticket")?.addEventListener("click", handlers.onOpenTicketTab);

  body.querySelector("#risk-run-auto-btn")?.addEventListener("click", () => {
    void handlers.onRunAutoCycle();
  });

  body.querySelectorAll<HTMLButtonElement>("[data-exec-mode]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const target = btn.dataset.execMode || "PAPER_DEMO";
      const fb = body.querySelector("#exec-mode-feedback");
      void (async () => {
        const res = await handlers.onSetRoutingMode(target);
        if (fb) {
          if (res.ok === false) {
            fb.innerHTML = `<span class="neg-txt"><strong>${escHtml(res.code || "LOCKED")}:</strong> ${escHtml(res.detail || "Mode switch blocked.")}</span>`;
          } else {
            fb.innerHTML = `<span class="pos-txt">Switched active execution mode to <strong>${escHtml(res.mode || target)}</strong>.</span>`;
          }
        }
      })();
    });
  });

  body.querySelectorAll<HTMLButtonElement>("[data-demo-preset]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const inp = body.querySelector<HTMLInputElement>("#demo-initial-usd");
      if (inp && btn.dataset.demoPreset) inp.value = btn.dataset.demoPreset;
    });
  });

  body.querySelector("#demo-apply-btn")?.addEventListener("click", () => {
    const cap = Number(body.querySelector<HTMLInputElement>("#demo-initial-usd")?.value || 10000);
    const risk = Number(body.querySelector<HTMLInputElement>("#demo-risk-pct")?.value || 1.0);
    const prof = String(body.querySelector<HTMLSelectElement>("#demo-risk-profile")?.value || "FIXED");
    const reset = Boolean(body.querySelector<HTMLInputElement>("#demo-reset-chk")?.checked);
    const fb = body.querySelector("#demo-config-feedback");
    void (async () => {
      const res = await handlers.onConfigureDemo(cap, risk, prof, reset);
      if (fb) {
        fb.innerHTML = `<span class="pos-txt">Demo updated: $${Number(res.initial_usd ?? cap).toFixed(2)} • Risk ${Number(res.demo_risk_pct ?? risk).toFixed(1)}% (${escHtml(res.risk_profile || prof)})${reset ? " (ledger reset)" : ""}.</span>`;
      }
    })();
  });
}

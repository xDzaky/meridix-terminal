/**
 * MERIDIX 1-Month Causal Market Replay, Auto-Follow Camera & Browser Video Recorder.
 * Runs 100% client-side via composite <canvas> + MediaRecorder (0% VPS CPU/RAM load).
 */

import {
  type ChartAnnotationLine,
  type ChartAnnotationPosition,
  type ChartAnnotationZone,
  getTradingViewReplayContext,
  setTradingViewReplayLock,
} from "./chart.ts";

export interface ReplayBar {
  time: number;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
}

export interface ReplayTimelineEntry {
  bar_index: number;
  timestamp_utc: string;
  analyzed_candles: number;
  trend_bias?: string;
  structures_added?: Array<{ id?: string; type: string; top: number; bottom: number; origin_time: number }>;
  structures_updated?: Array<{ id: string; status: string; end_time: number }>;
  bos_choch?: Array<{ type: string; price: number }>;
  liquidity_events?: Array<{ type: string; price: number; id?: string }>;
  trade_event?: {
    action: string;
    side?: string;
    entry: number;
    sl: number;
    tp1?: number;
    tp2?: number;
    rr?: number;
    realized_r?: number;
    analysis_tags?: string[];
  } | null;
  stats_snapshot?: {
    equity_usd: number;
    return_pct: number;
    trades: number;
    win_rate: number;
  };
}

export interface ReplayMonthPayload {
  meta: {
    symbol: string;
    timeframe: string;
    month: string;
    total_bars: number;
    warmup_bars: number;
  };
  bars: ReplayBar[];
  timeline: ReplayTimelineEntry[];
}

export type VideoFormat = "16:9" | "9:16";

export interface ReplayStateCallbacks {
  onStatus: (text: string) => void;
  onProgress: (barIdx: number, totalBars: number, entry: ReplayTimelineEntry | null) => void;
  onRecordingChange: (recording: boolean) => void;
  onExitReplay: () => void;
}

export class CausalReplayRecorder {
  private payload: ReplayMonthPayload | null = null;
  private timelineByBar = new Map<number, ReplayTimelineEntry>();
  private currentIdx = 0;
  private playing = false;
  private speedCps = 15; // candles per second
  private videoFormat: VideoFormat = "16:9";
  private microPauseMs = 800;
  private pauseUntilTs = 0;
  private lastTickTs = 0;
  private barAccumulator = 0;
  private rafId: number | null = null;

  // Incremental causal state rendered during replay
  private zones: ChartAnnotationZone[] = [];
  private lines: ChartAnnotationLine[] = [];
  private positions: ChartAnnotationPosition[] = [];
  private latestEntry: ReplayTimelineEntry | null = null;
  private latestTradeNote = "Scanning causal HTF structure...";
  private latestTags: string[] = [];
  private ema50Series: Array<{ time: number; value: number }> = [];
  private ema200Series: Array<{ time: number; value: number }> = [];
  private lastPlottedTime = -1;

  // Browser MediaRecorder state
  private compositeCanvas: HTMLCanvasElement;
  private mediaRecorder: MediaRecorder | null = null;
  private recordedChunks: Blob[] = [];
  private isRecording = false;
  private callbacks: ReplayStateCallbacks;

  constructor(callbacks: ReplayStateCallbacks) {
    this.callbacks = callbacks;
    this.compositeCanvas = document.createElement("canvas");
    this.compositeCanvas.width = 1920;
    this.compositeCanvas.height = 1080;
  }

  public isLoaded(): boolean {
    return this.payload !== null;
  }

  public isPlaying(): boolean {
    return this.playing;
  }

  public getRecording(): boolean {
    return this.isRecording;
  }

  public setSpeed(cps: number): void {
    this.speedCps = Math.max(1, Math.min(60, cps));
  }

  public setFormat(fmt: VideoFormat): void {
    this.videoFormat = fmt;
    if (fmt === "9:16") {
      this.compositeCanvas.width = 1080;
      this.compositeCanvas.height = 1920;
    } else {
      this.compositeCanvas.width = 1920;
      this.compositeCanvas.height = 1080;
    }
  }

  public loadPayload(payload: ReplayMonthPayload): void {
    this.pause();
    if (this.isRecording) {
      this.stopRecordingAndSave();
    }
    setTradingViewReplayLock(true);
    this.payload = payload;
    this.timelineByBar.clear();
    for (const ev of payload.timeline) {
      this.timelineByBar.set(ev.bar_index, ev);
    }
    // Precompute causal EMA50 & EMA200 on replay bars so indicator lines match replay prices cleanly
    this.ema50Series = [];
    this.ema200Series = [];
    let e50 = payload.bars[0]?.close ?? 0;
    let e200 = payload.bars[0]?.close ?? 0;
    const k50 = 2 / 51;
    const k200 = 2 / 201;
    for (const b of payload.bars) {
      e50 = b.close * k50 + e50 * (1 - k50);
      e200 = b.close * k200 + e200 * (1 - k200);
      this.ema50Series.push({ time: b.time, value: Number(e50.toFixed(2)) });
      this.ema200Series.push({ time: b.time, value: Number(e200.toFixed(2)) });
    }
    // Start at bar 25 (or 0 if short) so candles & initial SMC structures are immediately visible
    const initialIdx = Math.min(25, Math.max(0, payload.bars.length - 1));
    this.resetToIndex(initialIdx);
    this.callbacks.onStatus(
      `Loaded ${payload.meta.symbol} ${payload.meta.timeframe} (${payload.meta.month} • ${payload.meta.total_bars} bars)`,
    );
  }

  public resetToIndex(targetIdx: number): void {
    if (!this.payload || this.payload.bars.length === 0) return;
    const clamped = Math.max(0, Math.min(this.payload.bars.length - 1, targetIdx));
    this.zones = [];
    this.lines = [];
    this.positions = [];
    this.latestEntry = null;
    this.latestTradeNote = "Scanning causal HTF structure...";
    this.latestTags = [];

    const ctx = getTradingViewReplayContext();
    const slice = this.payload.bars.slice(0, clamped + 1);
    ctx.setReplayBars(
      slice,
      this.ema50Series.slice(0, clamped + 1),
      this.ema200Series.slice(0, clamped + 1),
    );
    this.lastPlottedTime = slice[slice.length - 1]?.time ?? -1;

    for (let i = 0; i <= clamped; i++) {
      this.applyBarEvents(i);
    }
    this.currentIdx = clamped;
    this.syncOverlayAndCamera();
    this.callbacks.onProgress(this.currentIdx + 1, this.payload.bars.length, this.latestEntry);
  }

  public step(delta: number): void {
    if (!this.payload) return;
    this.pause();
    this.resetToIndex(this.currentIdx + delta);
  }

  public play(): void {
    if (!this.payload || this.payload.bars.length === 0) return;
    if (this.currentIdx >= this.payload.bars.length - 1) {
      this.resetToIndex(0);
    }
    this.playing = true;
    this.lastTickTs = performance.now();
    this.barAccumulator = 0;
    this.loop();
  }

  public pause(): void {
    this.playing = false;
    if (this.rafId !== null) {
      cancelAnimationFrame(this.rafId);
      this.rafId = null;
    }
  }

  public stop(): void {
    this.pause();
    if (this.isRecording) {
      this.stopRecordingAndSave();
    }
    setTradingViewReplayLock(false);
  }

  public startRecording(): boolean {
    if (!this.payload) return false;
    if (typeof MediaRecorder === "undefined") {
      this.callbacks.onStatus("MediaRecorder tidak didukung di browser ini.");
      return false;
    }
    this.setFormat(this.videoFormat);
    const stream = this.compositeCanvas.captureStream(60);
    const mimeCandidates = [
      "video/mp4;codecs=avc1",
      "video/mp4",
      "video/webm;codecs=vp9",
      "video/webm;codecs=vp8",
      "video/webm",
    ];
    let chosenMime = "";
    for (const m of mimeCandidates) {
      if (MediaRecorder.isTypeSupported(m)) {
        chosenMime = m;
        break;
      }
    }

    this.recordedChunks = [];
    try {
      this.mediaRecorder = new MediaRecorder(stream, {
        mimeType: chosenMime || undefined,
        videoBitsPerSecond: 8_000_000,
      });
    } catch {
      this.mediaRecorder = new MediaRecorder(stream);
    }

    this.mediaRecorder.ondataavailable = (ev) => {
      if (ev.data && ev.data.size > 0) {
        this.recordedChunks.push(ev.data);
      }
    };
    this.mediaRecorder.onstop = () => {
      const ext = chosenMime.includes("mp4") ? "mp4" : "webm";
      const blob = new Blob(this.recordedChunks, { type: chosenMime || "video/webm" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      const meta = this.payload?.meta;
      a.href = url;
      a.download = `meridix_${meta?.symbol ?? "BTCUSDT"}_${meta?.timeframe ?? "1H"}_${meta?.month ?? "replay"}.${ext}`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 4000);
      this.isRecording = false;
      this.callbacks.onRecordingChange(false);
      this.callbacks.onStatus(`Video tersimpan: ${a.download}`);
    };

    this.mediaRecorder.start(250);
    this.isRecording = true;
    this.callbacks.onRecordingChange(true);
    this.callbacks.onStatus(`Recording (${this.videoFormat})...`);
    if (!this.playing) {
      this.play();
    }
    return true;
  }

  public stopRecordingAndSave(): void {
    if (this.mediaRecorder && this.mediaRecorder.state !== "inactive") {
      this.mediaRecorder.stop();
    } else {
      this.isRecording = false;
      this.callbacks.onRecordingChange(false);
    }
  }

  private applyBarEvents(idx: number): boolean {
    if (!this.payload) return false;
    const bar = this.payload.bars[idx];
    const ev = this.timelineByBar.get(idx);
    // Extend fresh OBs to current bar time
    for (const z of this.zones) {
      if (z.status === "FRESH") {
        z.t_end = bar.time;
      }
    }
    if (!ev) return false;

    this.latestEntry = ev;
    if (ev.structures_added) {
      for (const s of ev.structures_added) {
        this.zones.push({
          id: s.id,
          kind: s.type,
          label: s.type === "BULL_OB" ? "BULL OB" : "BEAR OB",
          side: s.type === "BULL_OB" ? "LONG" : "SHORT",
          direction: s.type === "BULL_OB" ? "BULLISH" : "BEARISH",
          status: "FRESH",
          t_start: s.origin_time,
          t_end: bar.time,
          low: s.bottom,
          high: s.top,
        });
      }
      if (this.zones.length > 12) this.zones = this.zones.slice(-12);
    }

    if (ev.structures_updated) {
      for (const u of ev.structures_updated) {
        const z = this.zones.find((item) => item.id === u.id);
        if (z) {
          z.status = u.status;
          z.t_end = u.end_time;
        }
      }
    }

    if (ev.bos_choch) {
      for (const b of ev.bos_choch) {
        this.lines.push({
          kind: b.type,
          label: b.type.includes("CHoCH") ? "CHoCH" : "BOS",
          status: "CONFIRMED",
          t_start: this.payload.bars[Math.max(0, idx - 6)].time,
          t_end: bar.time,
          price: b.price,
        });
      }
    }

    if (ev.liquidity_events) {
      for (const lq of ev.liquidity_events) {
        const dup = this.lines.some((ln) => ln.status === "SWEPT" && Math.abs(ln.price - lq.price) / Math.max(bar.close, 1) < 0.004);
        if (!dup) {
          this.lines.push({
            kind: lq.type.startsWith("BSL") ? "BSL" : "SSL",
            label: lq.type.startsWith("BSL") ? "BSL × SWEPT" : "SSL × SWEPT",
            status: "SWEPT",
            t_start: this.payload.bars[Math.max(0, idx - 8)].time,
            t_end: bar.time,
            price: lq.price,
          });
        }
      }
    }
    if (this.lines.length > 8) this.lines = this.lines.slice(-8);

    if (ev.trade_event) {
      const te = ev.trade_event;
      this.latestTags = te.analysis_tags ?? [];
      this.latestTradeNote = `${te.action} @ ${te.entry.toFixed(2)}${te.rr ? ` (RR ${te.rr}R)` : ""}`;
      if (te.action === "OPEN_LONG" || te.action === "OPEN_SHORT") {
        const side = te.action === "OPEN_LONG" ? "LONG" : "SHORT";
        this.positions.push({
          side,
          t_start: bar.time,
          t_end: bar.time + 3600 * 12,
          entry: te.entry,
          sl: te.sl,
          tp: te.tp2 ?? te.tp1 ?? te.entry,
          label: `${side} [LIVE]`,
          reason: this.latestTags.join(" + "),
        });
      } else if (this.positions.length > 0) {
        const lastP = this.positions[this.positions.length - 1];
        lastP.t_end = bar.time;
        if (te.action === "TP_HIT") lastP.label = `${lastP.side} [TP]`;
        else if (te.action === "SL_HIT") lastP.label = `${lastP.side} [SL]`;
        else if (te.action === "BEP_HIT") lastP.label = `${lastP.side} [BEP]`;
      }
      return true;
    }
    return false;
  }

  private syncOverlayAndCamera(): void {
    if (!this.payload) return;
    const ctx = getTradingViewReplayContext();
    const visibleTimes = this.payload.bars.slice(0, this.currentIdx + 1).map((b) => b.time);
    const bias = this.latestEntry?.trend_bias ?? "NEUTRAL";
    const hudTxt = `REPLAY ${this.payload.meta.symbol} ${this.payload.meta.timeframe} | Bias: ${bias} | ${this.latestTradeNote}`;
    ctx.setReplayAnnotations(
      {
        zones: this.zones,
        lines: this.lines,
        positions: this.positions,
      },
      visibleTimes,
      hudTxt,
    );
    if (ctx.chart) {
      ctx.chart.timeScale().setVisibleLogicalRange({
        from: Math.max(0, this.currentIdx - 70),
        to: this.currentIdx + 14,
      });
    }
  }

  private drawCompositeFrame(): void {
    if (!this.isRecording || !this.payload) return;
    const c = this.compositeCanvas;
    const g = c.getContext("2d");
    if (!g) return;
    const W = c.width;
    const H = c.height;

    g.fillStyle = "#050507";
    g.fillRect(0, 0, W, H);

    const ctx = getTradingViewReplayContext();
    const headerH = this.videoFormat === "9:16" ? 150 : 84;
    const footerH = this.videoFormat === "9:16" ? 310 : 128;
    const chartH = H - headerH - footerH;

    // 1. Chart Canvas + Overlay Canvas
    if (ctx.chart && typeof ctx.chart.takeScreenshot === "function") {
      try {
        const shot = ctx.chart.takeScreenshot();
        g.drawImage(shot, 0, headerH, W, chartH);
      } catch {
        // Fallback if canvas tainted
      }
    }
    if (ctx.overlayCanvas) {
      try {
        g.drawImage(ctx.overlayCanvas, 0, headerH, W, chartH);
      } catch {
        // Ignore overlay draw failure
      }
    }

    // 2. Top MERIDIX HUD Header
    g.fillStyle = "rgba(10, 12, 18, 0.94)";
    g.fillRect(0, 0, W, headerH);
    g.strokeStyle = "rgba(0, 229, 153, 0.35)";
    g.lineWidth = 2;
    g.beginPath();
    g.moveTo(0, headerH);
    g.lineTo(W, headerH);
    g.stroke();

    const meta = this.payload.meta;
    const curBar = this.payload.bars[this.currentIdx];
    const utcStr = curBar ? new Date(curBar.time * 1000).toISOString().replace("T", " ").slice(0, 16) + " UTC" : "";
    const analyzed = this.latestEntry?.analyzed_candles ?? meta.warmup_bars + this.currentIdx + 1;

    g.fillStyle = "#00E599";
    g.font = "700 28px monospace";
    g.fillText("MERIDIX", 28, 42);
    g.fillStyle = "#F1F5F9";
    g.font = "600 22px monospace";
    g.fillText(`${meta.symbol} • ${meta.timeframe}  |  ${utcStr}`, 175, 42);
    g.fillStyle = "#94A3B8";
    g.font = "500 18px monospace";
    g.fillText(
      `Candles Analyzed: ${analyzed} / ${meta.warmup_bars + meta.total_bars}   •   Bias: ${this.latestEntry?.trend_bias ?? "NEUTRAL"}`,
      28,
      headerH - 18,
    );

    // 3. Bottom HUD: Left = Live Analysis Card, Right = Live Equity & PnL Badge
    const footY = headerH + chartH;
    g.fillStyle = "rgba(10, 12, 18, 0.96)";
    g.fillRect(0, footY, W, footerH);
    g.strokeStyle = "rgba(148, 163, 184, 0.25)";
    g.beginPath();
    g.moveTo(0, footY);
    g.lineTo(W, footY);
    g.stroke();

    g.fillStyle = "#00E599";
    g.font = "700 18px monospace";
    g.fillText("LIVE SMC/ICT ANALYSIS", 28, footY + 34);
    g.fillStyle = "#F8FAFC";
    g.font = "600 20px monospace";
    g.fillText(this.latestTradeNote, 28, footY + 66);
    g.fillStyle = "#94A3B8";
    g.font = "500 16px monospace";
    g.fillText(
      this.latestTags.length > 0 ? this.latestTags.join("  •  ") : "Waiting for Premium/Discount POI + Liquidity Confirmation",
      28,
      footY + 98,
    );

    // Equity & PnL Badge
    const stats = this.latestEntry?.stats_snapshot ?? { equity_usd: 100, return_pct: 0, trades: 0, win_rate: 0 };
    const eqX = this.videoFormat === "9:16" ? 28 : W - 430;
    const eqY = this.videoFormat === "9:16" ? footY + 150 : footY + 34;
    g.fillStyle = "#94A3B8";
    g.font = "600 16px monospace";
    g.fillText("PAPER EQUITY ($100 START)", eqX, eqY);
    g.fillStyle = stats.return_pct >= 0 ? "#00E599" : "#FF4D6A";
    g.font = "700 30px monospace";
    const sign = stats.return_pct >= 0 ? "+" : "";
    g.fillText(`$${stats.equity_usd.toFixed(2)}  (${sign}${stats.return_pct.toFixed(1)}%)`, eqX, eqY + 36);
    g.fillStyle = "#CBD5E1";
    g.font = "500 16px monospace";
    g.fillText(`Trades: ${stats.trades}   •   Win/BEP: ${stats.win_rate.toFixed(1)}%`, eqX, eqY + 66);
  }

  private loop = (): void => {
    if (!this.playing || !this.payload) return;
    const now = performance.now();
    const dtSec = Math.min(0.1, (now - this.lastTickTs) / 1000);
    this.lastTickTs = now;

    if (now >= this.pauseUntilTs) {
      this.barAccumulator += dtSec * this.speedCps;
      const steps = Math.floor(this.barAccumulator);
      if (steps > 0) {
        this.barAccumulator -= steps;
        const ctx = getTradingViewReplayContext();
        for (let s = 0; s < steps; s++) {
          if (this.currentIdx >= this.payload.bars.length - 1) {
            this.playing = false;
            this.drawCompositeFrame();
            if (this.isRecording) {
              this.stopRecordingAndSave();
            }
            this.callbacks.onStatus("Replay selesai.");
            return;
          }
          this.currentIdx += 1;
          const b = this.payload.bars[this.currentIdx];
          if (ctx.candleSeries && typeof ctx.candleSeries.update === "function" && b.time >= this.lastPlottedTime) {
            ctx.updateReplayBar(b, this.ema50Series[this.currentIdx], this.ema200Series[this.currentIdx]);
            this.lastPlottedTime = b.time;
          } else {
            ctx.setReplayBars(
              this.payload.bars.slice(0, this.currentIdx + 1),
              this.ema50Series.slice(0, this.currentIdx + 1),
              this.ema200Series.slice(0, this.currentIdx + 1),
            );
            this.lastPlottedTime = b.time;
          }
          const hasTradeEvent = this.applyBarEvents(this.currentIdx);
          if (hasTradeEvent) {
            this.pauseUntilTs = now + this.microPauseMs;
            break;
          }
        }
        this.syncOverlayAndCamera();
        this.callbacks.onProgress(this.currentIdx + 1, this.payload.bars.length, this.latestEntry);
      }
    }

    this.drawCompositeFrame();
    this.rafId = requestAnimationFrame(this.loop);
  };
}

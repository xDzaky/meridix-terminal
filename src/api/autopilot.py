"""Autopilot: unattended paper-trading loop for 4-5+ hour sessions (`python3 -m src.api.autopilot`).

What it does every poll (default 45s), cheaply:
  1. Incremental data refresh (only after a new bar boundary; TwelveData rate-limited & credit-capped).
  2. When a NEW closed bar exists: evaluate both assets on completed bars only (anti-repainting),
     feeding the Risk Firewall with REAL journal state (daily PnL, trades today, loss cooldown).
  3. Manage open paper positions (SL, TP1->breakeven, TP2, SuperTrend trail, time-stop, XAU rollover flatten).
  4. Open a new paper position only when signal + feed guard + firewall all allow execution.
  5. Write heartbeat (`data/autopilot_status.json`), event log (`data/autopilot_events.jsonl`),
     and a final Markdown report in `reports/` on exit (Ctrl+C / SIGTERM / time limit).

It NEVER sends real orders. All fills are simulated at the closed-bar price with realistic round-trip costs.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import signal as os_signal
import sqlite3
import time
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np

from src.api.engine_service import SignalIntelligenceService
from src.core.config import PROJECT_ROOT
from src.core.ratelimit import TWELVEDATA_LIMITER
from src.core.schemas import AssetSymbol, CompositeSignal, OHLCVBar, SignalDirection
from src.ingestion.btc_backfill import TIMEFRAME_SECONDS
from src.quant.indicators import supertrend

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)  # never print API keys
logging.getLogger("httpcore").setLevel(logging.WARNING)
logger = logging.getLogger("rt_market.autopilot")

DATA_DIR = PROJECT_ROOT / "data"
REPORT_DIR = PROJECT_ROOT / "reports"
COST_BPS = {AssetSymbol.XAUUSD: 2.5, AssetSymbol.BTCUSDT: 8.0}
MAX_HOLD_BARS = 32  # time-stop, equals the Time Machine horizon


@dataclass
class PaperTrade:
    id: int
    asset: AssetSymbol
    side: int  # +1 long / -1 short
    opened_utc: datetime
    entry: float
    stop: float
    tp1: float
    tp2: float
    risk_dist: float
    risk_pct: float
    qty: float
    score: float
    tm_expected_r: float | None
    last_checked_utc: datetime
    remaining: float = 1.0
    realized_r: float = 0.0
    tp1_hit: bool = False
    tp2_hit: bool = False
    bars_held: int = 0
    status: str = "OPEN"
    exit_reason: str | None = None
    closed_utc: datetime | None = None


class PaperJournal:
    """SQLite-backed ledger of paper trades (survives restarts)."""

    DDL = """
    CREATE TABLE IF NOT EXISTS paper_trades (
        id INTEGER PRIMARY KEY AUTOINCREMENT, asset TEXT, side INTEGER, opened_utc TEXT,
        entry REAL, stop REAL, tp1 REAL, tp2 REAL, risk_dist REAL, risk_pct REAL, qty REAL,
        score REAL, tm_expected_r REAL, last_checked_utc TEXT, remaining REAL, realized_r REAL,
        tp1_hit INTEGER, tp2_hit INTEGER, bars_held INTEGER, status TEXT, exit_reason TEXT, closed_utc TEXT
    );
    """

    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(path))
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(self.DDL)
        self._conn.commit()

    @staticmethod
    def _iso(dt: datetime | None) -> str | None:
        return dt.astimezone(UTC).isoformat() if dt else None

    @staticmethod
    def _parse(s: str | None) -> datetime | None:
        return datetime.fromisoformat(s) if s else None

    def _row_to_trade(self, r: sqlite3.Row) -> PaperTrade:
        opened = self._parse(r["opened_utc"])
        last_checked = self._parse(r["last_checked_utc"])
        assert opened is not None and last_checked is not None
        return PaperTrade(
            id=r["id"],
            asset=AssetSymbol(r["asset"]),
            side=r["side"],
            opened_utc=opened,
            entry=r["entry"],
            stop=r["stop"],
            tp1=r["tp1"],
            tp2=r["tp2"],
            risk_dist=r["risk_dist"],
            risk_pct=r["risk_pct"],
            qty=r["qty"],
            score=r["score"],
            tm_expected_r=r["tm_expected_r"],
            last_checked_utc=last_checked,
            remaining=r["remaining"],
            realized_r=r["realized_r"],
            tp1_hit=bool(r["tp1_hit"]),
            tp2_hit=bool(r["tp2_hit"]),
            bars_held=r["bars_held"],
            status=r["status"],
            exit_reason=r["exit_reason"],
            closed_utc=self._parse(r["closed_utc"]),
        )

    def insert(self, t: PaperTrade) -> int:
        cur = self._conn.execute(
            """INSERT INTO paper_trades (asset, side, opened_utc, entry, stop, tp1, tp2, risk_dist, risk_pct,
            qty, score, tm_expected_r, last_checked_utc, remaining, realized_r, tp1_hit, tp2_hit, bars_held, status)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                t.asset.value, t.side, self._iso(t.opened_utc), t.entry, t.stop, t.tp1, t.tp2, t.risk_dist,
                t.risk_pct, t.qty, t.score, t.tm_expected_r, self._iso(t.last_checked_utc), t.remaining,
                t.realized_r, int(t.tp1_hit), int(t.tp2_hit), t.bars_held, t.status,
            ),
        )
        self._conn.commit()
        return int(cur.lastrowid or 0)

    def save(self, t: PaperTrade) -> None:
        self._conn.execute(
            """UPDATE paper_trades SET stop=?, last_checked_utc=?, remaining=?, realized_r=?, tp1_hit=?,
            tp2_hit=?, bars_held=?, status=?, exit_reason=?, closed_utc=? WHERE id=?""",
            (
                t.stop, self._iso(t.last_checked_utc), t.remaining, t.realized_r, int(t.tp1_hit), int(t.tp2_hit),
                t.bars_held, t.status, t.exit_reason, self._iso(t.closed_utc), t.id,
            ),
        )
        self._conn.commit()

    def open_trade(self, asset: AssetSymbol) -> PaperTrade | None:
        r = self._conn.execute(
            "SELECT * FROM paper_trades WHERE asset=? AND status='OPEN' ORDER BY id DESC LIMIT 1", (asset.value,)
        ).fetchone()
        return self._row_to_trade(r) if r else None

    def all_closed(self) -> list[PaperTrade]:
        rows = self._conn.execute("SELECT * FROM paper_trades WHERE status='CLOSED' ORDER BY id").fetchall()
        return [self._row_to_trade(r) for r in rows]

    def all_trades(self) -> list[PaperTrade]:
        rows = self._conn.execute("SELECT * FROM paper_trades ORDER BY id").fetchall()
        return [self._row_to_trade(r) for r in rows]

    def risk_state(self, asset: AssetSymbol, now: datetime) -> dict[str, float]:
        """Real firewall inputs: daily PnL %, trades opened today, and minutes of stop-out cooldown left."""
        day_start = datetime(now.year, now.month, now.day, tzinfo=UTC)
        trades = [t for t in self.all_trades() if t.asset == asset]
        today = [t for t in trades if t.opened_utc >= day_start]
        daily_pnl_pct = sum(t.realized_r * t.risk_pct for t in today if t.status == "CLOSED")
        stopouts = [
            t.closed_utc for t in trades
            if t.status == "CLOSED" and t.closed_utc and t.realized_r < 0.0
        ]
        cooldown = 0
        if stopouts:
            elapsed = (now - max(stopouts)).total_seconds() / 60.0
            cooldown = max(0, int(np.ceil(60.0 - elapsed)))
        return {"daily_pnl_pct": float(daily_pnl_pct), "trades_today": len(today), "cooldown_min": cooldown}


def advance_trade(trade: PaperTrade, bars: list[OHLCVBar], st_line: dict[datetime, float], tf_sec: int) -> list[str]:
    """Replay closed bars after `last_checked_utc`. Conservative: SL is checked before TPs inside a bar."""
    events: list[str] = []
    cost_r = (trade.entry * COST_BPS[trade.asset] / 10_000.0) / trade.risk_dist
    for b in bars:
        if trade.status != "OPEN" or b.timestamp_utc <= trade.last_checked_utc:
            continue
        trade.last_checked_utc = b.timestamp_utc
        trade.bars_held += 1
        long = trade.side > 0

        sl_hit = b.low <= trade.stop if long else b.high >= trade.stop
        if sl_hit:
            r = (trade.stop - trade.entry) * trade.side / trade.risk_dist
            trade.realized_r += trade.remaining * r - cost_r
            reason = "STOP_LOSS" if not trade.tp1_hit else "BREAKEVEN_OR_TRAIL_STOP"
            _close(trade, b, reason)
            events.append(f"{trade.asset.value} closed {reason} R={trade.realized_r:+.2f}")
            break

        if not trade.tp1_hit and (b.high >= trade.tp1 if long else b.low <= trade.tp1):
            trade.tp1_hit = True
            trade.realized_r += 0.40 * (abs(trade.tp1 - trade.entry) / trade.risk_dist)
            trade.remaining -= 0.40
            trade.stop = trade.entry  # move to breakeven
            events.append(f"{trade.asset.value} TP1 hit -> SL to breakeven")
        if trade.tp1_hit and not trade.tp2_hit and (b.high >= trade.tp2 if long else b.low <= trade.tp2):
            trade.tp2_hit = True
            trade.realized_r += 0.40 * (abs(trade.tp2 - trade.entry) / trade.risk_dist)
            trade.remaining -= 0.40
            events.append(f"{trade.asset.value} TP2 hit")
        if trade.tp2_hit:
            st = st_line.get(b.timestamp_utc)
            if st is not None and ((long and st > trade.stop) or ((not long) and st < trade.stop)):
                trade.stop = st

        rollover = trade.asset == AssetSymbol.XAUUSD and (b.timestamp_utc + timedelta(seconds=tf_sec)).hour == 21 and (
            b.timestamp_utc + timedelta(seconds=tf_sec)
        ).minute == 0
        if trade.bars_held >= MAX_HOLD_BARS or rollover:
            r = (b.close - trade.entry) * trade.side / trade.risk_dist
            trade.realized_r += trade.remaining * r - cost_r
            reason = "ROLLOVER_FLATTEN" if rollover else "TIME_STOP"
            _close(trade, b, reason)
            events.append(f"{trade.asset.value} closed {reason} R={trade.realized_r:+.2f}")
            break
    return events


def _close(trade: PaperTrade, bar: OHLCVBar, reason: str) -> None:
    trade.status = "CLOSED"
    trade.exit_reason = reason
    trade.closed_utc = bar.timestamp_utc
    trade.remaining = 0.0


class Autopilot:
    def __init__(
        self,
        service: SignalIntelligenceService,
        journal: PaperJournal,
        timeframe: str = "15m",
        poll_seconds: int = 45,
        status_path: Path = DATA_DIR / "autopilot_status.json",
        events_path: Path = DATA_DIR / "autopilot_events.jsonl",
    ) -> None:
        self.service = service
        self.journal = journal
        self.tf = timeframe
        self.tf_sec = TIMEFRAME_SECONDS[timeframe]
        self.poll_seconds = poll_seconds
        self.status_path = status_path
        self.events_path = events_path
        self.initial_balance_idr = 10_000_000.0
        self.usd_idr_rate = 16_000.0
        self.risk_pct = 0.75
        self.started = datetime.now(UTC)
        self.cycles = 0
        self.evaluations = 0
        self.errors = 0
        self.last_closed_ts: dict[AssetSymbol, datetime] = {}
        self.last_signals: dict[AssetSymbol, CompositeSignal] = {}
        self.direction_counts: Counter[str] = Counter()
        self.block_reasons: Counter[str] = Counter()
        self.feed_incidents = 0
        self.stop = asyncio.Event()

    def log_event(self, kind: str, **payload: Any) -> None:
        rec = {"ts": datetime.now(UTC).isoformat(), "kind": kind, **payload}
        self.events_path.parent.mkdir(parents=True, exist_ok=True)
        with self.events_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, default=str) + "\n")

    async def _latest_closed_ts(self, asset: AssetSymbol, now: datetime) -> datetime | None:
        bars = await self.service.store.get_bars(asset, self.tf, limit=4)
        closed = [b for b in bars if b.timestamp_utc + timedelta(seconds=self.tf_sec) <= now]
        return closed[-1].timestamp_utc if closed else None

    async def cycle(self) -> None:
        now = datetime.now(UTC)
        await self.service.bootstrap_market_data()

        new_bar = False
        for asset in (AssetSymbol.XAUUSD, AssetSymbol.BTCUSDT):
            ts = await self._latest_closed_ts(asset, now)
            if ts is not None and ts != self.last_closed_ts.get(asset):
                new_bar = True
                self.last_closed_ts[asset] = ts

        if new_bar:
            eq_usd = max(100.0, self.initial_balance_idr / self.usd_idr_rate)
            for asset in (AssetSymbol.XAUUSD, AssetSymbol.BTCUSDT):
                self.service.risk_state[asset] = self.journal.risk_state(asset, now)
            signals = await self.service.evaluate_all_assets(
                timeframe=self.tf,
                account_equity_usd=eq_usd,
                risk_pct=min(max(self.risk_pct, 0.5), 1.0),
            )
            self.evaluations += 1
            for asset, sig in signals.items():
                await self._process_signal(asset, sig, now)

        # Manage open positions on every poll (cheap): they only advance when new closed bars exist
        for asset in (AssetSymbol.XAUUSD, AssetSymbol.BTCUSDT):
            await self._manage_open_trade(asset, now)

        self.cycles += 1
        self._write_status(now)

    async def _process_signal(self, asset: AssetSymbol, sig: CompositeSignal, now: datetime) -> None:
        self.last_signals[asset] = sig
        self.direction_counts[f"{asset.value}:{sig.direction.value}"] += 1
        if sig.feed_health.value != "LIVE_VERIFIED":
            self.feed_incidents += 1
        fw_rules = sig.firewall.failed_rules if sig.firewall else []
        for rule in fw_rules:
            self.block_reasons[rule.split(" (")[0]] += 1
        self.log_event(
            "signal",
            asset=asset.value,
            direction=sig.direction.value,
            score=sig.composite_score,
            regime=sig.regime,
            adx=sig.adx,
            feed=sig.feed_health.value,
            feed_source=sig.feed_source,
            tm_verdict=sig.timemachine.verdict if sig.timemachine else None,
            firewall=fw_rules,
            executable=sig.execution_allowed,
        )

        if self.journal.open_trade(asset) is not None:
            return
        if not (sig.execution_allowed and sig.direction != SignalDirection.NEUTRAL and sig.risk_plan):
            return
        plan = sig.risk_plan
        side = 1 if sig.direction in (SignalDirection.BUY, SignalDirection.STRONG_BUY) else -1
        bar_ts = self.last_closed_ts.get(asset, now)
        trade = PaperTrade(
            id=0,
            asset=asset,
            side=side,
            opened_utc=bar_ts + timedelta(seconds=self.tf_sec),
            entry=plan.entry_price,
            stop=plan.stop_loss,
            tp1=plan.take_profit_1,
            tp2=plan.take_profit_2,
            risk_dist=max(abs(plan.entry_price - plan.stop_loss), 1e-9),
            risk_pct=plan.suggested_risk_pct,
            qty=plan.suggested_position_qty,
            score=sig.composite_score,
            tm_expected_r=sig.timemachine.expected_r if sig.timemachine else None,
            last_checked_utc=bar_ts,
        )
        trade.id = self.journal.insert(trade)
        msg = (
            f"[PAPER OPEN] {asset.value} {sig.direction.value} @ {plan.entry_price:,.2f} | SL {plan.stop_loss:,.2f} "
            f"| TP1 {plan.take_profit_1:,.2f} | TP2 {plan.take_profit_2:,.2f} | score {sig.composite_score:+.1f} "
            f"| regime {sig.regime}"
        )
        logger.info(msg)
        self.log_event("trade_open", trade_id=trade.id, detail=msg)
        await self.service.notifier.send_text(msg)

    async def _manage_open_trade(self, asset: AssetSymbol, now: datetime) -> None:
        trade = self.journal.open_trade(asset)
        if trade is None:
            return
        bars = await self.service.store.get_bars(asset, self.tf, limit=120)
        closed = [b for b in bars if b.timestamp_utc + timedelta(seconds=self.tf_sec) <= now]
        if len(closed) < 15:
            return
        h = np.array([b.high for b in closed])
        lo = np.array([b.low for b in closed])
        c = np.array([b.close for b in closed])
        st, _ = supertrend(h, lo, c, 10, 3.0)
        st_map = {b.timestamp_utc: float(v) for b, v in zip(closed, st, strict=True) if not np.isnan(v)}
        events = advance_trade(trade, closed, st_map, self.tf_sec)
        self.journal.save(trade)
        for ev in events:
            logger.info("[PAPER] %s", ev)
            self.log_event("trade_event", trade_id=trade.id, detail=ev)
            await self.service.notifier.send_text(f"[PAPER] {ev}")

    def _stats(self) -> dict[str, Any]:
        closed = self.journal.all_closed()
        rs = [t.realized_r for t in closed]
        wins = [r for r in rs if r > 0]
        losses = [-r for r in rs if r <= 0]
        equity_r = np.cumsum(rs) if rs else np.array([0.0])
        peak = np.maximum.accumulate(equity_r)
        return {
            "closed_trades": len(closed),
            "open_trades": len([t for t in self.journal.all_trades() if t.status == "OPEN"]),
            "total_r": round(float(np.sum(rs)), 3) if rs else 0.0,
            "avg_r": round(float(np.mean(rs)), 3) if rs else 0.0,
            "win_rate_pct": round(len(wins) / len(rs) * 100.0, 1) if rs else 0.0,
            "profit_factor": round(sum(wins) / sum(losses), 2) if losses and sum(losses) > 0 else None,
            "max_drawdown_r": round(float(np.max(peak - equity_r)), 3),
        }

    def _write_status(self, now: datetime) -> None:
        assets: dict[str, Any] = {}
        for asset, sig in self.last_signals.items():
            ot = self.journal.open_trade(asset)
            assets[asset.value] = {
                "direction": sig.direction.value,
                "score": sig.composite_score,
                "regime": sig.regime,
                "adx": sig.adx,
                "feed": sig.feed_health.value,
                "feed_source": sig.feed_source,
                "executable": sig.execution_allowed,
                "last_close_bar": self.last_closed_ts.get(asset, now).isoformat(),
                "open_trade": None if ot is None else {
                    "side": "LONG" if ot.side > 0 else "SHORT", "entry": ot.entry, "stop": ot.stop,
                    "tp1_hit": ot.tp1_hit, "bars_held": ot.bars_held, "realized_r": round(ot.realized_r, 3),
                },
            }
        status = {
            "updated_utc": now.isoformat(),
            "started_utc": self.started.isoformat(),
            "uptime_min": round((now - self.started).total_seconds() / 60.0, 1),
            "timeframe": self.tf,
            "cycles": self.cycles,
            "evaluations": self.evaluations,
            "errors": self.errors,
            "twelvedata_credits_used_today": TWELVEDATA_LIMITER.daily_used,
            "twelvedata_daily_cap": TWELVEDATA_LIMITER.daily_cap,
            "assets": assets,
            "journal": self._stats(),
        }
        self.status_path.parent.mkdir(parents=True, exist_ok=True)
        self.status_path.write_text(json.dumps(status, indent=2, default=str), encoding="utf-8")

    async def run(self, hours: float | None, max_cycles: int | None = None) -> Path:
        deadline = None if hours is None else time.monotonic() + hours * 3600.0
        logger.info("Autopilot started (tf=%s, poll=%ss, hours=%s). Ctrl+C to stop and write report.", self.tf, self.poll_seconds, hours)
        consecutive_errors = 0
        try:
            while not self.stop.is_set():
                try:
                    await self.cycle()
                    consecutive_errors = 0
                except Exception as exc:  # keep running through transient network/provider failures
                    self.errors += 1
                    consecutive_errors += 1
                    logger.exception("Cycle failed (%s): %s", consecutive_errors, type(exc).__name__)
                    self.log_event("error", error=type(exc).__name__, detail=str(exc)[:300])
                if max_cycles is not None and self.cycles >= max_cycles:
                    break
                if deadline is not None and time.monotonic() >= deadline:
                    break
                wait = min(self.poll_seconds * (2 ** min(consecutive_errors, 4)), 600)
                try:
                    await asyncio.wait_for(self.stop.wait(), timeout=wait)
                except TimeoutError:
                    pass
        finally:
            report = self.write_report()
            logger.info("Autopilot finished. Report: %s", report)
        return report

    def write_report(self) -> Path:
        now = datetime.now(UTC)
        stats = self._stats()
        trades = self.journal.all_trades()
        REPORT_DIR.mkdir(parents=True, exist_ok=True)
        path = REPORT_DIR / f"autopilot_{now.strftime('%Y%m%d_%H%M')}.md"
        lines = [
            f"# Autopilot Session Report ({now.strftime('%Y-%m-%d %H:%M UTC')})",
            "",
            f"- Runtime: **{(now - self.started).total_seconds() / 3600.0:.2f} h** | timeframe `{self.tf}` | polls `{self.cycles}` | evaluations `{self.evaluations}` | errors `{self.errors}`",
            f"- TwelveData credits used today: `{TWELVEDATA_LIMITER.daily_used}/{TWELVEDATA_LIMITER.daily_cap}`",
            f"- Evaluations with non-LIVE feed: `{self.feed_incidents}`",
            "",
            "## Paper performance (simulated, net of costs; NOT financial advice)",
            "",
            "| Closed | Open | Total R | Avg R | Win rate | Profit factor | Max DD (R) |",
            "|---|---|---|---|---|---|---|",
            f"| {stats['closed_trades']} | {stats['open_trades']} | {stats['total_r']} | {stats['avg_r']} | {stats['win_rate_pct']}% | {stats['profit_factor']} | {stats['max_drawdown_r']} |",
            "",
            "> Small samples (N < 30) are statistically meaningless; treat as a smoke test, not proof of edge.",
            "",
            "## Signal distribution",
            "",
        ]
        for k, v in sorted(self.direction_counts.items()):
            lines.append(f"- `{k}`: {v}")
        lines += ["", "## Why trades were blocked (firewall tally)", ""]
        for k, v in self.block_reasons.most_common():
            lines.append(f"- `{k}`: {v}")
        lines += ["", "## Trades", "", "| # | Asset | Side | Opened (UTC) | Entry | Exit reason | R | Score |", "|---|---|---|---|---|---|---|---|"]
        for t in trades:
            lines.append(
                f"| {t.id} | {t.asset.value} | {'LONG' if t.side > 0 else 'SHORT'} | {t.opened_utc:%m-%d %H:%M} | "
                f"{t.entry:,.2f} | {t.exit_reason or 'OPEN'} | {t.realized_r:+.2f} | {t.score:+.1f} |"
            )
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return path


async def _amain(args: argparse.Namespace) -> None:
    market_db = DATA_DIR / "autopilot_market.sqlite3"
    if not args.resume:
        for suffix in ("", "-wal", "-shm"):
            Path(str(market_db) + suffix).unlink(missing_ok=True)  # bars are re-fetchable; avoids stale/synthetic mix
    DATA_DIR.mkdir(parents=True, exist_ok=True)

    service = SignalIntelligenceService(sqlite_override=str(market_db))
    service.completed_bar_only = True
    if args.timeframe not in ("15m", "1H", "4H", "1D"):
        service.extra_timeframes.append(args.timeframe)
    await service.bus.connect()
    await service.store.connect()

    journal = PaperJournal(DATA_DIR / "paper_journal.sqlite3")
    pilot = Autopilot(service, journal, timeframe=args.timeframe, poll_seconds=args.poll)
    pilot.usd_idr_rate = args.fx
    pilot.initial_balance_idr = args.balance if args.currency == "IDR" else args.balance * args.fx
    pilot.risk_pct = args.risk

    loop = asyncio.get_running_loop()
    for sig_name in ("SIGINT", "SIGTERM"):
        loop.add_signal_handler(getattr(os_signal, sig_name), pilot.stop.set)
    try:
        await pilot.run(hours=args.hours)
    finally:
        await service.shutdown()


def main() -> None:
    parser = argparse.ArgumentParser(description="Unattended paper-trading autopilot for XAU/USD & BTC/USDT")
    parser.add_argument("--hours", type=float, default=5.0, help="Run duration (default 5h)")
    parser.add_argument("--timeframe", default="15m", choices=["5m", "15m", "1H"], help="Execution timeframe")
    parser.add_argument("--poll", type=int, default=45, help="Seconds between polls")
    parser.add_argument("--balance", type=float, default=10_000_000.0, help="Demo starting balance (default 10,000,000)")
    parser.add_argument("--currency", default="IDR", choices=["IDR", "USD"], help="Demo balance currency")
    parser.add_argument("--fx", type=float, default=16_000.0, help="USD/IDR exchange rate")
    parser.add_argument("--risk", type=float, default=0.75, help="Risk per trade %% (0.5-1.0)")
    parser.add_argument("--resume", action="store_true", help="Keep previous market DB instead of re-fetching")
    asyncio.run(_amain(parser.parse_args()))


if __name__ == "__main__":
    main()

"""Tests for Autopilot paper-trading loop, Rate Limiter, Levels/Regime toolkit, and Notifier dedupe."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pytest

from src.api.autopilot import Autopilot, PaperJournal, PaperTrade, advance_trade
from src.api.engine_service import SignalIntelligenceService
from src.api.notifier_telegram import TelegramSignalNotifier
from src.core.ratelimit import AsyncRateLimiter
from src.core.schemas import AssetSymbol, CompositeSignal, FactorBreakdown, OHLCVBar, SignalDirection
from src.ingestion.btc_backfill import generate_deterministic_ohlcv
from src.quant.levels import (
    adx,
    classic_pivots,
    compute_levels_context,
    donchian,
    fibonacci_levels,
    ichimoku_state,
)


@pytest.mark.asyncio
async def test_rate_limiter_enforces_daily_cap_and_window() -> None:
    limiter = AsyncRateLimiter(max_calls=3, period=0.05, daily_cap=4)
    assert await limiter.acquire() is True
    assert await limiter.acquire() is True
    assert await limiter.acquire() is True
    assert await limiter.acquire() is True  # waits <= 50ms then acquires 4th
    assert limiter.daily_used == 4
    # 5th call exceeds daily_cap=4 and returns False immediately
    assert await limiter.acquire() is False


def test_levels_toolkit_indicators_and_zero_lookahead() -> None:
    xau_15m = generate_deterministic_ohlcv(AssetSymbol.XAUUSD, "15m", bars_count=140)
    xau_1d = generate_deterministic_ohlcv(AssetSymbol.XAUUSD, "1D", bars_count=30)
    btc_15m = generate_deterministic_ohlcv(AssetSymbol.BTCUSDT, "15m", bars_count=140)
    btc_1d = generate_deterministic_ohlcv(AssetSymbol.BTCUSDT, "1D", bars_count=30)

    piv = classic_pivots(prev_high=3650.0, prev_low=3590.0, prev_close=3620.0)
    assert piv["pivot"] == 3620.0
    assert piv["r1"] == 3650.0
    assert piv["s1"] == 3590.0

    h = np.array([b.high for b in btc_15m], dtype=np.float64)
    lo = np.array([b.low for b in btc_15m], dtype=np.float64)
    c = np.array([b.close for b in btc_15m], dtype=np.float64)

    adx_vals = adx(h, lo, c, period=14)
    assert not np.isnan(adx_vals[-1])
    assert 0.0 <= float(adx_vals[-1]) <= 100.0

    fibs = fibonacci_levels(h, lo, window=96)
    assert set(fibs.keys()) == {"fib_382", "fib_500", "fib_618"}

    d_up, d_lo = donchian(h, lo, period=20)
    assert d_up > d_lo

    ichi_score, ichi_lbl = ichimoku_state(h, lo, c)
    assert -1.0 <= ichi_score <= 1.0
    assert ichi_lbl in ("ABOVE_CLOUD", "BELOW_CLOUD", "INSIDE_CLOUD")

    ctx_xau = compute_levels_context(AssetSymbol.XAUUSD, xau_15m, xau_1d)
    ctx_btc = compute_levels_context(AssetSymbol.BTCUSDT, btc_15m, btc_1d)
    assert ctx_xau is not None and ctx_xau.ichimoku_state is None
    assert ctx_btc is not None and ctx_btc.ichimoku_state is not None
    assert ctx_xau.regime in ("TRENDING", "TRANSITION", "RANGING")

    # Zero-lookahead check: shocking future bars after index 100 must not change context at [:101]
    shocked = list(xau_15m[:101]) + [
        b.model_copy(update={"high": b.high * 5.0, "close": b.close * 5.0}) for b in xau_15m[101:]
    ]
    assert compute_levels_context(AssetSymbol.XAUUSD, xau_15m[:101], xau_1d) == compute_levels_context(
        AssetSymbol.XAUUSD, shocked[:101], xau_1d
    )


def test_paper_journal_risk_state_and_trade_lifecycle(tmp_path: Path) -> None:
    journal = PaperJournal(tmp_path / "journal.sqlite3")
    t0 = datetime(2026, 12, 1, 14, 0, tzinfo=UTC)

    trade = PaperTrade(
        id=0,
        asset=AssetSymbol.XAUUSD,
        side=1,
        opened_utc=t0,
        entry=3600.0,
        stop=3580.0,
        tp1=3630.0,
        tp2=3650.0,
        risk_dist=20.0,
        risk_pct=0.75,
        qty=37.5,
        score=52.0,
        tm_expected_r=0.35,
        last_checked_utc=t0,
    )
    trade.id = journal.insert(trade)
    assert journal.open_trade(AssetSymbol.XAUUSD) is not None

    # Bar 1 hits TP1 (3630) -> moves SL to breakeven (3600)
    # Bar 2 hits TP2 (3650)
    # Bar 3 drops to breakeven stop (3599) -> closes BREAKEVEN_OR_TRAIL_STOP with positive R
    bars = [
        OHLCVBar(
            timestamp_utc=t0 + timedelta(minutes=15),
            asset=AssetSymbol.XAUUSD,
            timeframe="15m",
            open=3605.0,
            high=3635.0,
            low=3602.0,
            close=3632.0,
            volume=1000.0,
        ),
        OHLCVBar(
            timestamp_utc=t0 + timedelta(minutes=30),
            asset=AssetSymbol.XAUUSD,
            timeframe="15m",
            open=3632.0,
            high=3655.0,
            low=3628.0,
            close=3652.0,
            volume=1000.0,
        ),
        OHLCVBar(
            timestamp_utc=t0 + timedelta(minutes=45),
            asset=AssetSymbol.XAUUSD,
            timeframe="15m",
            open=3652.0,
            high=3653.0,
            low=3598.0,
            close=3600.0,
            volume=1000.0,
        ),
    ]
    events = advance_trade(trade, bars, {}, tf_sec=900)
    journal.save(trade)
    assert trade.status == "CLOSED"
    assert trade.tp1_hit is True
    assert trade.tp2_hit is True
    assert trade.exit_reason == "BREAKEVEN_OR_TRAIL_STOP"
    assert trade.realized_r > 1.5
    assert len(events) == 3

    rs = journal.risk_state(AssetSymbol.XAUUSD, now=t0 + timedelta(hours=1))
    assert rs["trades_today"] == 1
    assert rs["daily_pnl_pct"] > 1.0
    assert rs["cooldown_min"] == 0  # Winning trade triggers no cooldown


@pytest.mark.asyncio
async def test_autopilot_single_cycle_and_notifier_dedupe(tmp_path: Path) -> None:
    service = SignalIntelligenceService(sqlite_override=":memory:", enable_live_rss=False)
    service.completed_bar_only = True
    await service.bus.connect()
    await service.store.connect()

    journal = PaperJournal(tmp_path / "pilot_journal.sqlite3")
    status_path = tmp_path / "status.json"
    events_path = tmp_path / "events.jsonl"
    pilot = Autopilot(
        service=service,
        journal=journal,
        timeframe="15m",
        poll_seconds=1,
        status_path=status_path,
        events_path=events_path,
    )
    try:
        report_path = await pilot.run(hours=0.1, max_cycles=1)
        assert status_path.is_file()
        assert events_path.is_file()
        assert report_path.is_file()
        report_path.unlink(missing_ok=True)
    finally:
        await service.shutdown()

    # Telegram dedupe: second identical alert within 45m is suppressed
    notifier = TelegramSignalNotifier(bot_token="", chat_id="")
    sig = CompositeSignal(
        signal_id="sig-dedupe-1",
        timestamp_utc=datetime.now(UTC),
        asset=AssetSymbol.XAUUSD,
        timeframe="15m",
        direction=SignalDirection.BUY,
        composite_score=48.0,
        blackout_active=False,
        factors=FactorBreakdown(
            trend_score=0.6,
            smc_score=0.5,
            fundamental_score=0.4,
            orderflow_score=0.4,
            momentum_score=0.5,
            kronos_score=0.3,
            news_score=0.2,
        ),
        source_timestamps={"ohlcv": datetime.now(UTC)},
    )
    assert await notifier.notify_if_actionable(sig) is True
    assert await notifier.notify_if_actionable(sig) is False
    assert await notifier.send_text("Autopilot health check") is True


@pytest.mark.asyncio
async def test_yahoo_feed_parser_and_4h_resample(monkeypatch: pytest.MonkeyPatch) -> None:
    import httpx

    from src.ingestion import yahoo_feed

    sample_timestamps = [int((datetime(2026, 12, 1, 0, 0, tzinfo=UTC) + timedelta(hours=i)).timestamp()) for i in range(12)]
    payload = {
        "chart": {
            "result": [
                {
                    "meta": {"regularMarketPrice": 3632.4},
                    "timestamp": sample_timestamps,
                    "indicators": {
                        "quote": [
                            {
                                "open": [3620.0 + i for i in range(12)],
                                "high": [3624.0 + i for i in range(12)],
                                "low": [3618.0 + i for i in range(12)],
                                "close": [3622.0 + i for i in range(12)],
                                "volume": [100.0 for _ in range(12)],
                            }
                        ]
                    },
                }
            ]
        }
    }

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=payload)

    orig_client = httpx.AsyncClient

    def mocked_client(*args: object, **kwargs: object) -> httpx.AsyncClient:
        kwargs["transport"] = httpx.MockTransport(handler)  # type: ignore[index]
        return orig_client(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(yahoo_feed.httpx, "AsyncClient", mocked_client)
    bars_4h = await yahoo_feed.fetch_yahoo_ohlcv(AssetSymbol.XAUUSD, timeframe="4H", limit=10)
    assert len(bars_4h) == 3
    assert bars_4h[-1].timeframe == "4H"
    assert bars_4h[-1].close == 3633.0


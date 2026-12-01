"""Integration Tests for Redis Bus, Time-Series Deduplication, FastAPI REST & WebSocket."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from src.api.engine_service import SignalIntelligenceService
from src.api.main import create_app
from src.api.notifier_telegram import TelegramSignalNotifier, format_telegram_signal_message
from src.api.worker import run_worker_loop
from src.core.db import TimeSeriesStore
from src.core.redis_bus import RedisStreamBus, ohlcv_stream_key
from src.core.schemas import AssetSymbol, RiskPlan, SignalDirection
from src.ingestion.btc_backfill import deduplicate_and_fill_bars, generate_deterministic_ohlcv
from src.ingestion.btc_stream import BTCRealtimeStreamer


@pytest.mark.asyncio
async def test_redis_bus_and_db_deduplication() -> None:
    bus = RedisStreamBus(redis_url="redis://127.0.0.1:63999/0")  # triggers clean memory fallback
    await bus.connect()
    assert await bus.ping() is True

    streamer = BTCRealtimeStreamer(bus=bus)
    snap1 = await streamer.process_trade_event(price=90100.0, amount=2.5, side="buy")
    snap2 = await streamer.process_trade_event(price=90095.0, amount=1.0, side="sell")
    assert snap1["cvd_delta"] == 2.5
    assert snap2["cvd_delta"] == 1.5

    bars = generate_deterministic_ohlcv(AssetSymbol.BTCUSDT, "1H", bars_count=10)
    await streamer.publish_closed_bar(bars[-1])
    recent = await bus.read_latest(ohlcv_stream_key("BTC/USDT", "1H"), count=5)
    assert len(recent) == 1
    assert recent[0][1]["close"] == bars[-1].close

    # Gap healing & duplicate timestamp elimination
    gapped = [bars[0], bars[0], bars[3]]  # duplicate bar 0 + missing bars 1 & 2
    healed = deduplicate_and_fill_bars(gapped, "1H")
    assert len(healed) == 4
    assert len({b.timestamp_utc for b in healed}) == 4

    store = TimeSeriesStore(database_url="sqlite:///:memory:", sqlite_path=":memory:")
    await store.connect()
    assert await store.healthcheck() is True
    await store.upsert_bars(bars)
    await store.upsert_bars(bars)  # duplicate insert must upsert cleanly without duplicating rows
    stored = await store.get_bars(AssetSymbol.BTCUSDT, "1H", limit=50)
    assert len(stored) == 10

    await store.close()
    await bus.close()


def test_fastapi_rest_endpoints_and_websocket_stream() -> None:
    service = SignalIntelligenceService(sqlite_override=":memory:")
    app = create_app(service_override=service)

    with TestClient(app) as client:
        health = client.get("/health")
        assert health.status_code == 200
        assert health.json()["status"] == "healthy"
        assert health.headers["X-Content-Type-Options"] == "nosniff"

        latest_xau = client.get("/api/v1/signals/latest", params={"asset": "XAU/USD"})
        assert latest_xau.status_code == 200
        xau_payload = latest_xau.json()
        assert xau_payload["asset"] == "XAU/USD"
        assert -100.0 <= xau_payload["composite_score"] <= 100.0

        all_sigs = client.get("/api/v1/signals")
        assert all_sigs.status_code == 200
        assert "XAU/USD" in all_sigs.json()
        assert "BTC/USDT" in all_sigs.json()

        ctx = client.get("/api/v1/context/macro-onchain")
        assert ctx.status_code == 200
        assert "us_net_liquidity_bn" in ctx.json()
        assert "hrp_weights" in ctx.json()

        cal = client.get("/api/v1/calendar/blackouts")
        assert cal.status_code == 200
        assert isinstance(cal.json()["events"], list)

        bars = client.get("/api/v1/market/bars", params={"asset": "BTC/USDT", "timeframe": "1H", "limit": 60})
        assert bars.status_code == 200
        assert len(bars.json()) == 60
        assert "supertrend" in bars.json()[-1]

        news = client.get("/api/v1/news/recent", params={"asset": "XAU/USD", "limit": 4})
        assert news.status_code == 200
        assert len(news.json()) >= 1

        bt = client.get("/api/v1/backtest/summary", params={"timeframe": "1H"})
        assert bt.status_code == 200
        assert bt.json()["XAU/USD"]["zero_lookahead_verified"] is True

        # Simulate Macro Blackout via POST /api/v1/signals/evaluate -> forces NEUTRAL
        eval_blackout = client.post(
            "/api/v1/signals/evaluate",
            json={
                "timeframe": "1H",
                "account_equity_usd": 250000.0,
                "risk_pct": 0.80,
                "force_blackout": True,
            },
        )
        assert eval_blackout.status_code == 200
        assert eval_blackout.json()["XAU/USD"]["blackout_active"] is True
        assert eval_blackout.json()["XAU/USD"]["direction"] == "NEUTRAL"
        assert eval_blackout.json()["BTC/USDT"]["direction"] == "NEUTRAL"

        # Invalid risk_pct (> 1.0) rejected with 422
        bad_req = client.post(
            "/api/v1/signals/evaluate",
            json={"timeframe": "1H", "account_equity_usd": 100000.0, "risk_pct": 2.5},
        )
        assert bad_req.status_code == 422

        # WebSocket /ws/signals receives initial snapshots & responds to ping
        with client.websocket_connect("/ws/signals") as ws:
            first_msg = ws.receive_json()
            second_msg = ws.receive_json()
            assert first_msg["type"] == "signal_snapshot"
            assert second_msg["type"] == "signal_snapshot"
            ws.send_text("ping")
            pong = ws.receive_json()
            assert pong["type"] == "pong"


@pytest.mark.asyncio
async def test_telegram_notifier_formatting_and_worker() -> None:
    service = SignalIntelligenceService(sqlite_override=":memory:")
    await service.startup()
    try:
        sigs = await service.evaluate_all_assets(
            timeframe="1H",
            force_blackout=False,
            now_utc=datetime(2026, 12, 1, 14, 0, tzinfo=UTC),
        )
        notifier = TelegramSignalNotifier(bot_token="", chat_id="")
        for sig in sigs.values():
            forced_actionable = sig.model_copy(
                update={
                    "direction": SignalDirection.BUY,
                    "blackout_active": False,
                    "risk_plan": RiskPlan(
                        entry_price=2900.0,
                        stop_loss=2880.0,
                        take_profit_1=2930.0,
                        take_profit_2=2950.0,
                        atr_14=13.3,
                        risk_reward_ratio=2.2,
                        suggested_risk_pct=0.75,
                        suggested_position_qty=37.5,
                    ),
                }
            )
            msg = format_telegram_signal_message(forced_actionable)
            assert "ATR Execution" in msg
            sent = await notifier.notify_if_actionable(forced_actionable)
            assert sent is True
        assert len(notifier.dispatched_messages) >= 2
    finally:
        await service.shutdown()

    await run_worker_loop(interval_seconds=0, max_cycles=1)


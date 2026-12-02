"""v4 Live-Demo 100% Replay Parity, SIGKILL Crash-Recovery & Strategy Rule Tests."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pytest

from src.core.schemas import AssetSymbol, CapitalConfig, OHLCVBar
from src.data_lake.loader_duckdb import get_data_lake
from src.live.adapters import PaperBrokerAdapter, SimulatedBrokerAdapter
from src.live.daemon import SingleEngineCoordinator
from src.live.state_store import LiveStateStore
from src.quant.regime import chandelier_exit, kaufman_efficiency_ratio, volatility_target_multiplier
from src.strategies.btc_alpha_v2 import BTCAlphaV2
from src.strategies.xau_alpha_v2 import XAUAlphaV2, is_in_xau_killzone


def test_xau_killzone_and_btc_regime_math() -> None:
    assert is_in_xau_killzone(datetime(2026, 5, 1, 8, 30, tzinfo=UTC)) == (True, "LONDON_KILLZONE")
    assert is_in_xau_killzone(datetime(2026, 5, 1, 14, 0, tzinfo=UTC)) == (True, "NY_OVERLAP_KILLZONE")
    assert is_in_xau_killzone(datetime(2026, 5, 1, 3, 0, tzinfo=UTC))[0] is False
    assert is_in_xau_killzone(datetime(2026, 5, 1, 21, 0, tzinfo=UTC))[0] is False

    # Monotonic trend -> KER near 1.0; oscillating chop -> KER near 0.0
    trend_c = np.linspace(100.0, 200.0, 60)
    chop_c = np.array([100.0 + (2.0 if i % 2 == 0 else -2.0) for i in range(60)])
    assert kaufman_efficiency_ratio(trend_c, 20)[-1] > 0.95
    assert kaufman_efficiency_ratio(chop_c, 20)[-1] < 0.15

    ce_l, _ = chandelier_exit(trend_c * 1.01, trend_c * 0.99, trend_c, period=22, multiplier=3.0)
    assert ce_l[-1] < trend_c[-1]
    down_c = np.linspace(200.0, 100.0, 60)
    _, ce_s = chandelier_exit(down_c * 1.01, down_c * 0.99, down_c, period=22, multiplier=3.0)
    assert ce_s[-1] > down_c[-1]

    w_vol = volatility_target_multiplier(trend_c, bars_per_day=24, lookback_days=2)
    assert np.all((w_vol >= 0.50) & (w_vol <= 1.25))


@pytest.mark.asyncio
async def test_live_demo_replay_parity_100_percent() -> None:
    """PRD v4 Sprint 4: Replay parity_log in Backtest Engine -> 100% Signal & State Match Rate."""
    lake = get_data_lake()
    bars, _ = lake.load_bars(AssetSymbol.BTCUSDT, timeframe="1h", start_date="2026-01-01", end_date="2026-02-05")
    assert len(bars) >= 260
    warmup = bars[:200]
    live_slice = bars[200:280]

    # 1. Run Live Paper Daemon & record parity_log
    paper_store = LiveStateStore(":memory:")
    paper_adapter = PaperBrokerAdapter()
    paper_coord = SingleEngineCoordinator(
        strategy=BTCAlphaV2(),
        adapter=paper_adapter,
        state_store=paper_store,
        capital_config=CapitalConfig(initial_balance=10_000_000.0, currency="IDR", allow_micro_lot_override=True),
        record_parity=True,
    )
    paper_coord.load_warmup_bars(warmup)
    for b in live_slice:
        await paper_coord.process_closed_bar(b, macro_score=0.25)

    recorded = paper_store.read_parity_log(AssetSymbol.BTCUSDT.value)
    assert len(recorded) == len(live_slice)

    # 2. Replay exact same bars in Backtest Engine
    bt_store = LiveStateStore(":memory:")
    bt_adapter = SimulatedBrokerAdapter()
    bt_coord = SingleEngineCoordinator(
        strategy=BTCAlphaV2(),
        adapter=bt_adapter,
        state_store=bt_store,
        capital_config=CapitalConfig(initial_balance=10_000_000.0, currency="IDR", allow_micro_lot_override=True),
        record_parity=True,
    )
    bt_coord.load_warmup_bars(warmup)
    for b in live_slice:
        await bt_coord.process_closed_bar(b, macro_score=0.25)

    replayed = bt_store.read_parity_log(AssetSymbol.BTCUSDT.value)
    assert len(replayed) == len(recorded)

    signal_matches = sum(
        1
        for r1, r2 in zip(recorded, replayed, strict=True)
        if r1["signal_action"] == r2["signal_action"]
        and r1["setup_name"] == r2["setup_name"]
        and abs(r1["score"] - r2["score"]) < 1e-6
    )
    state_matches = sum(
        1
        for r1, r2 in zip(recorded, replayed, strict=True)
        if r1["position_state"] == r2["position_state"]
    )
    assert signal_matches == len(recorded), "Signal Match Rate must be 100%"
    assert state_matches == len(recorded), "Staged TP & BEP State Match Rate must be 100%"

    paper_store.close()
    bt_store.close()


@pytest.mark.asyncio
async def test_sigkill_crash_recovery_reconciles_bep_armed_without_duplicates(tmp_path: Path) -> None:
    """PRD v4 Sprint 2: Simulate SIGKILL mid-trade after TP1 fill -> restart reconciles BEP_ARMED cleanly."""
    db_file = tmp_path / "live_state.sqlite3"
    broker = PaperBrokerAdapter()

    # Coordinator #1 opens a LONG XAU position cleanly via persisted state
    store1 = LiveStateStore(db_file)
    coord1 = SingleEngineCoordinator(
        strategy=XAUAlphaV2(),
        adapter=broker,
        state_store=store1,
        capital_config=CapitalConfig(initial_balance=10_000_000.0, currency="IDR", allow_micro_lot_override=True),
    )

    from src.core.engine_interface import EntryOrder
    from src.live.state_store import LivePositionRecord

    t0 = datetime(2026, 6, 1, 8, 0, tzinfo=UTC)
    broker.set_clock(t0)
    fill = await broker.place_market_or_limit_entry(
        EntryOrder(client_order_id="entry-crash-1", asset="XAU/USD", side="LONG", qty=1.0, reference_price=3600.0)
    )
    pos_id = f"pos-{fill.order_id}"
    sl_id = await broker.place_hard_stop_loss(pos_id, "XAU/USD", "LONG", 3580.0, 1.0, f"{pos_id}-sl-init")
    tp1_id = await broker.place_reduce_only_tp(pos_id, "XAU/USD", "LONG", "TP1", 3622.0, 0.4, f"{pos_id}-tp1")
    tp2_id = await broker.place_reduce_only_tp(pos_id, "XAU/USD", "LONG", "TP2", 3645.0, 0.4, f"{pos_id}-tp2")

    store1.record_order("entry-crash-1", fill.order_id, pos_id, "XAU/USD", "ENTRY", fill.fill_price, 1.0, "FILLED")
    store1.record_order(f"{pos_id}-sl-init", sl_id, pos_id, "XAU/USD", "SL_INIT", 3580.0, 1.0)
    store1.record_order(f"{pos_id}-tp1", tp1_id, pos_id, "XAU/USD", "TP1", 3622.0, 0.4)
    store1.record_order(f"{pos_id}-tp2", tp2_id, pos_id, "XAU/USD", "TP2", 3645.0, 0.4)
    store1.save_position(
        LivePositionRecord(
            position_id=pos_id,
            asset="XAU/USD",
            side="LONG",
            setup_name="XAU_SWEEP",
            state="OPEN_INITIAL",
            entry_price=fill.fill_price,
            initial_sl=3580.0,
            current_sl=3580.0,
            bep_price=3604.0,
            tp1_price=3622.0,
            tp2_price=3645.0,
            initial_qty=1.0,
            remaining_qty=1.0,
            risk_dist=20.0,
            sl_order_id=sl_id,
            tp1_order_id=tp1_id,
            tp2_order_id=tp2_id,
            opened_utc=t0.isoformat(),
        )
    )
    # Simulate SIGKILL: close store1 and drop coord1 from memory BEFORE TP1 fill happens on broker
    store1.close()
    del coord1

    # While daemon is dead, market hits TP1 (3625) on the broker!
    tp1_bar = OHLCVBar(
        timestamp_utc=t0 + timedelta(hours=1),
        asset=AssetSymbol.XAUUSD,
        timeframe="1H",
        open=3602.0,
        high=3628.0,
        low=3599.0,
        close=3624.0,
        volume=1500.0,
    )
    fills = broker.process_bar_fills(tp1_bar)
    assert len(fills) == 1 and fills[0][0].kind == "TP1"

    # Restart brand-new Coordinator #2 on same persistent DB & broker
    store2 = LiveStateStore(db_file)
    coord2 = SingleEngineCoordinator(strategy=XAUAlphaV2(), adapter=broker, state_store=store2)
    actions1 = await coord2.reconcile_with_broker()
    assert any(a.startswith("RECONCILED_BEP_ARMED:") for a in actions1)

    rec_pos = store2.get_open_position("XAU/USD")
    assert rec_pos is not None
    assert rec_pos.state == "BEP_ARMED"
    assert rec_pos.current_sl == pytest.approx(3604.0)
    assert rec_pos.remaining_qty == pytest.approx(0.6)
    orders_after_first = store2.count_orders_for_position(pos_id)

    # Second reconciliation must be 100% idempotent (ZERO duplicate orders)
    actions2 = await coord2.reconcile_with_broker()
    assert actions2 == []
    assert store2.count_orders_for_position(pos_id) == orders_after_first

    # Telegram control commands verification
    st = await coord2.handle_telegram_command("/status")
    assert st["open_position"] == "BEP_ARMED"
    paused = await coord2.handle_telegram_command("/pause")
    assert paused["paused"] is True
    flat = await coord2.handle_telegram_command("/flatten_all", latest_price=3620.0)
    assert flat["flattened"] is True
    assert store2.get_open_position("XAU/USD") is None
    store2.close()

"""v3 Unit & Integration Tests (`tests/test_v3_backtest_and_execution.py`).

Covers all PRD v3 Acceptance Criteria:
- True BEP net_pnl_usd >= 0.0 after round-trip spread & commission fees (XAU & BTC, LONG & SHORT)
- Worst-case intrabar fill resolution (SL wins when both SL & TP hit in same bar without 1m sub-bars)
- 1m sub-bar chronological fill resolution
- Capital Sizer: IDR/USD conversion, Rp10,000,000 XAU micro-lot floor guard, BTC fractional sizing,
  > 5% drawdown de-risking throttle, daily loss limit, and max trades per day
- Historical Data Lake speed & canonical multi-timeframe resampling
- Multi-Year WFA Backtest Engine & `POST /api/v1/backtest/run` + `GET /api/v1/data-lake/status`
"""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from src.api.engine_service import SignalIntelligenceService
from src.api.main import create_app
from src.backtest.multiyear_engine import MultiYearBacktestEngine
from src.core.config import AppSettings
from src.core.schemas import (
    AssetSymbol,
    BEPConfig,
    CapitalConfig,
    MarketRegime,
    MultiYearBacktestRequest,
    OHLCVBar,
)
from src.data_lake.loader_duckdb import HistoricalDataLake
from src.execution.capital_sizer import CapitalSizer
from src.execution.position_manager import PositionManager


@pytest.mark.parametrize("asset", [AssetSymbol.XAUUSD, AssetSymbol.BTCUSDT])
@pytest.mark.parametrize("side", ["LONG", "SHORT"])
def test_true_bep_guarantees_non_negative_net_pnl_after_fees(
    asset: AssetSymbol,
    side: str,
) -> None:
    mgr = PositionManager(BEPConfig(enabled=True, partial_close_tp1_pct=0.40, bep_atr_buffer=0.10))
    t0 = datetime(2025, 3, 10, 12, 0, tzinfo=UTC)
    entry = 3000.0 if asset == AssetSymbol.XAUUSD else 80_000.0
    atr_val = 15.0 if asset == AssetSymbol.XAUUSD else 800.0
    sl = entry - 1.5 * atr_val if side == "LONG" else entry + 1.5 * atr_val
    units = 2.0 if asset == AssetSymbol.XAUUSD else 0.05

    pos = mgr.open_position(
        trade_id=1,
        asset=asset,
        side=side,  # type: ignore[arg-type]
        regime=MarketRegime.TRENDING,
        entry_time=t0,
        entry_price=entry,
        stop_loss=sl,
        atr_14=atr_val,
        units=units,
    )

    # Bar 1: Hits TP1 cleanly without hitting SL -> arms True BEP
    if side == "LONG":
        bar1 = OHLCVBar(
            timestamp_utc=t0 + timedelta(hours=1),
            asset=asset,
            timeframe="1H",
            open=pos.entry_price,
            high=pos.tp1_price + atr_val * 0.2,
            low=pos.entry_price - atr_val * 0.2,
            close=pos.tp1_price,
            volume=1000.0,
        )
        # Bar 2: Reverses straight through BEP
        bar2 = OHLCVBar(
            timestamp_utc=t0 + timedelta(hours=2),
            asset=asset,
            timeframe="1H",
            open=pos.tp1_price,
            high=pos.tp1_price,
            low=pos.bep_price - atr_val * 0.5,
            close=pos.bep_price - atr_val * 0.4,
            volume=1000.0,
        )
    else:
        bar1 = OHLCVBar(
            timestamp_utc=t0 + timedelta(hours=1),
            asset=asset,
            timeframe="1H",
            open=pos.entry_price,
            high=pos.entry_price + atr_val * 0.2,
            low=pos.tp1_price - atr_val * 0.2,
            close=pos.tp1_price,
            volume=1000.0,
        )
        bar2 = OHLCVBar(
            timestamp_utc=t0 + timedelta(hours=2),
            asset=asset,
            timeframe="1H",
            open=pos.tp1_price,
            high=pos.bep_price + atr_val * 0.5,
            low=pos.tp1_price,
            close=pos.bep_price + atr_val * 0.4,
            volume=1000.0,
        )

    assert mgr.step_bar(pos, bar1, atr_14=atr_val) is False
    assert pos.bep_triggered is True
    assert pos.tp1_hit is True

    assert mgr.step_bar(pos, bar2, atr_14=atr_val) is True
    rec = mgr.to_trade_record(pos, bar2.timestamp_utc, equity_after_usd=1000.0, usd_idr_rate=16_000.0)
    assert rec.exit_reason == "BEP"
    assert rec.net_pnl_usd >= 0.0, f"True BEP must guarantee net_pnl >= 0 after fees, got {rec.net_pnl_usd}"


def test_worst_case_intrabar_fill_sl_wins_without_1m() -> None:
    mgr = PositionManager(BEPConfig(enabled=True))
    t0 = datetime(2025, 4, 1, 14, 0, tzinfo=UTC)
    pos = mgr.open_position(
        trade_id=2,
        asset=AssetSymbol.XAUUSD,
        side="LONG",
        regime=MarketRegime.TRENDING,
        entry_time=t0,
        entry_price=3000.0,
        stop_loss=2980.0,
        atr_14=12.0,
        units=1.0,
    )
    # Single violent bar touches BOTH SL (2970) and TP1 (3030)
    ambiguous_bar = OHLCVBar(
        timestamp_utc=t0 + timedelta(hours=1),
        asset=AssetSymbol.XAUUSD,
        timeframe="1H",
        open=3000.0,
        high=3050.0,
        low=2970.0,
        close=3040.0,
        volume=5000.0,
    )
    closed = mgr.step_bar(pos, ambiguous_bar, atr_14=12.0)
    assert closed is True
    assert pos.exit_reason == "SL"
    assert pos.bep_triggered is False


def test_intrabar_1m_subbars_resolve_exact_order() -> None:
    mgr = PositionManager(BEPConfig(enabled=True))
    t0 = datetime(2025, 4, 1, 14, 0, tzinfo=UTC)
    pos = mgr.open_position(
        trade_id=3,
        asset=AssetSymbol.XAUUSD,
        side="LONG",
        regime=MarketRegime.TRENDING,
        entry_time=t0,
        entry_price=3000.0,
        stop_loss=2980.0,
        atr_14=12.0,
        units=1.0,
    )
    parent = OHLCVBar(
        timestamp_utc=t0 + timedelta(hours=1),
        asset=AssetSymbol.XAUUSD,
        timeframe="1H",
        open=3000.0,
        high=3040.0,
        low=2975.0,
        close=2985.0,
        volume=5000.0,
    )
    sub_bars = [
        OHLCVBar(
            timestamp_utc=t0 + timedelta(minutes=10),
            asset=AssetSymbol.XAUUSD,
            timeframe="1m",
            open=3000.0,
            high=3035.0,
            low=2999.0,
            close=3030.0,
            volume=1200.0,
        ),
        OHLCVBar(
            timestamp_utc=t0 + timedelta(minutes=30),
            asset=AssetSymbol.XAUUSD,
            timeframe="1m",
            open=3030.0,
            high=3030.0,
            low=2975.0,
            close=2985.0,
            volume=1500.0,
        ),
    ]
    closed = mgr.step_bar(pos, parent, atr_14=12.0, sub_bars_1m=sub_bars)
    assert closed is True
    assert pos.bep_triggered is True
    assert pos.exit_reason == "BEP"


def test_capital_sizer_rp10m_xau_micro_lot_guard_and_btc_fractional() -> None:
    # Rp10,000,000 @ 16,000 = $625.00
    cfg_strict = CapitalConfig(
        initial_balance=10_000_000.0,
        currency="IDR",
        usd_idr_rate=16_000.0,
        risk_per_trade_pct=1.0,
        allow_micro_lot_override=False,
    )
    sizer = CapitalSizer(cfg_strict)
    assert sizer.current_equity_usd == pytest.approx(625.0)

    # XAU/USD with $25 SL: 0.01 lot (1 oz) = $25 risk = 4.0% > 2.0% -> MUST BLOCK
    res_xau_blocked = sizer.size_position(AssetSymbol.XAUUSD, entry_price=3600.0, stop_loss=3575.0)
    assert res_xau_blocked.allowed is False
    assert res_xau_blocked.status == "CAPITAL_GUARD_WARNING"
    assert res_xau_blocked.min_lot_risk_pct == pytest.approx(4.0, abs=0.05)
    assert sizer.blocked_by_capital_guard == 1

    # With allow_micro_lot_override=True (cent/nano account), exact 1% risk ($6.25) is allowed
    sizer_nano = CapitalSizer(cfg_strict.model_copy(update={"allow_micro_lot_override": True}))
    res_xau_nano = sizer_nano.size_position(AssetSymbol.XAUUSD, entry_price=3600.0, stop_loss=3575.0)
    assert res_xau_nano.allowed is True
    assert res_xau_nano.risk_usd <= 6.30

    # BTC/USDT supports fractional down to 0.0001 BTC -> exact 1% risk ($6.25) allowed without override
    res_btc = sizer.size_position(AssetSymbol.BTCUSDT, entry_price=60_000.0, stop_loss=59_000.0)
    assert res_btc.allowed is True
    assert res_btc.risk_usd == pytest.approx(6.25, abs=0.25)


def test_capital_sizer_drawdown_throttle_and_daily_limits() -> None:
    cfg = CapitalConfig(
        initial_balance=10_000.0,
        currency="USD",
        risk_per_trade_pct=1.0,
        max_daily_loss_pct=2.0,
        max_trades_per_day=2,
    )
    sizer = CapitalSizer(cfg)
    day1 = datetime(2025, 5, 1, 10, 0, tzinfo=UTC)
    day2 = datetime(2025, 5, 2, 10, 0, tzinfo=UTC)

    # Simulate 6% drawdown across day1 -> next day triggers 0.5x drawdown de-risking
    sizer.record_trade_closed(-600.0, day1)
    assert sizer.current_drawdown_pct == pytest.approx(6.0, abs=0.05)
    assert sizer.is_drawdown_throttled is True

    sized = sizer.size_position(AssetSymbol.BTCUSDT, entry_price=50_000.0, stop_loss=49_000.0, timestamp_utc=day2)
    assert sized.allowed is True
    assert sized.drawdown_throttle_active is True
    assert sized.effective_risk_pct == pytest.approx(0.5, abs=0.05)

    # Max trades per day enforcement
    sizer.record_trade_opened(day2)
    sizer.record_trade_opened(day2)
    blocked_trades = sizer.size_position(
        AssetSymbol.BTCUSDT, entry_price=50_000.0, stop_loss=49_000.0, timestamp_utc=day2
    )
    assert blocked_trades.allowed is False
    assert blocked_trades.status == "MAX_TRADES_BLOCKED"

    # Daily loss limit enforcement on day3
    day3 = datetime(2025, 5, 3, 10, 0, tzinfo=UTC)
    sizer.record_trade_closed(-250.0, day3)  # > 2% of $9,400
    blocked_loss = sizer.size_position(
        AssetSymbol.BTCUSDT, entry_price=50_000.0, stop_loss=49_000.0, timestamp_utc=day3
    )
    assert blocked_loss.allowed is False
    assert blocked_loss.status == "DAILY_LOSS_BLOCKED"


def test_historical_data_lake_speed_and_canonical_resampling() -> None:
    lake = HistoricalDataLake()
    t0 = time.perf_counter()
    df, src = lake.load_dataframe(AssetSymbol.XAUUSD, timeframe="4h", start_date="2020-01-01", end_date="2026-12-01")
    elapsed = time.perf_counter() - t0
    assert elapsed < 3.0
    assert len(df) >= 200
    assert df["timestamp_utc"].is_monotonic_increasing
    assert df["close"].isna().sum() == 0
    assert src != ""


def test_multiyear_backtest_api_endpoint() -> None:
    svc = SignalIntelligenceService(
        settings=AppSettings(twelvedata_api_key="", fred_api_key=""),
        sqlite_override=":memory:",
        enable_live_rss=False,
    )
    app = create_app(service_override=svc)
    with TestClient(app) as client:
        status_resp = client.get("/api/v1/data-lake/status")
        assert status_resp.status_code == 200
        assert "engine" in status_resp.json()

        payload = MultiYearBacktestRequest(
            asset="XAU/USD",
            timeframe="4h",
            start_date="2023-01-01",
            end_date="2026-12-01",
            capital=CapitalConfig(
                initial_balance=10_000_000.0,
                currency="IDR",
                usd_idr_rate=16_000.0,
                risk_per_trade_pct=1.0,
                allow_micro_lot_override=True,
            ),
            walk_forward=True,
        ).model_dump(mode="json")

        resp = client.post("/api/v1/backtest/run", json=payload)
        assert resp.status_code == 200
        body = resp.json()
        assert body["summary"]["initial_balance_idr"] == pytest.approx(10_000_000.0)
        assert body["summary"]["total_trades"] > 0
        assert len(body["equity_curve"]) > 5
        assert len(body["trades"]) == body["summary"]["total_trades"]
        assert len(body["summary"]["yearly_breakdown"]) >= 1


def test_multiyear_engine_direct_non_wfa_mode() -> None:
    eng = MultiYearBacktestEngine()
    res = eng.run(
        MultiYearBacktestRequest(
            asset="BTC/USDT",
            timeframe="4h",
            start_date="2024-01-01",
            end_date="2026-12-01",
            capital=CapitalConfig(initial_balance=10_000_000.0, currency="IDR"),
            walk_forward=False,
        )
    )
    assert res.summary.bars_evaluated > 100
    assert res.summary.initial_balance_idr == pytest.approx(10_000_000.0)

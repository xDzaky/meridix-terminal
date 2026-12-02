"""v7 Unit Tests: BUG-01..06 Fixes, BTCAlphaV2+, XAU_EXIT_V7 & Real-Money Broker Safety Lock."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from src.backtest.multiyear_engine import MultiYearBacktestEngine
from src.core.db import TimeSeriesStore
from src.core.schemas import AssetSymbol, CapitalConfig, MultiYearBacktestRequest, OHLCVBar
from src.ingestion.news_calendar import is_relevant_headline
from src.live.adapters import PaperBrokerAdapter
from src.live.broker_adapters import (
    GateIOFuturesLiveAdapter,
    OandaV20LiveAdapter,
    create_execution_adapter,
)
from src.strategies.btc_alpha_v2_plus import BTCAlphaV2Plus


@pytest.mark.asyncio
async def test_bug01_single_bar_outlier_guard_blocks_cliff_splice() -> None:
    store = TimeSeriesStore(database_url="sqlite:///:memory:", sqlite_path=":memory:")
    await store.connect()
    t0 = datetime(2026, 12, 1, 0, 0, tzinfo=UTC)
    bars = [
        OHLCVBar(timestamp_utc=t0 + timedelta(hours=i), asset=AssetSymbol.BTCUSDT, timeframe="1H", open=60000.0, high=60200.0, low=59800.0, close=60000.0, volume=100.0)
        for i in range(5)
    ]
    # Inject corrupted +45% single-bar outlier ($88,000 cliff!)
    bars.append(
        OHLCVBar(timestamp_utc=t0 + timedelta(hours=5), asset=AssetSymbol.BTCUSDT, timeframe="1H", open=88000.0, high=88500.0, low=87500.0, close=88000.0, volume=100.0)
    )
    inserted = await store.upsert_bars(bars)
    assert inserted == 5
    stored = await store.get_bars(AssetSymbol.BTCUSDT, "1H", limit=10)
    assert all(b.close < 65000.0 for b in stored)
    await store.close()


def test_bug06_strict_regex_news_filter_drops_tech_and_tutorials() -> None:
    assert is_relevant_headline("Gold extends losses as strong U.S. jobs data bolsters Fed rate-hike expectations", AssetSymbol.XAUUSD) is True
    assert is_relevant_headline("Amazon enters open-weight AI race with first frontier model", AssetSymbol.XAUUSD) is False
    assert is_relevant_headline("Warren Buffett dies at 96", AssetSymbol.XAUUSD) is False
    assert is_relevant_headline("How-to: timing your chart checks with the Check-In Panel", AssetSymbol.XAUUSD) is False

    assert is_relevant_headline("Spot Bitcoin ETF sees $450M net inflow as funding rates normalize", AssetSymbol.BTCUSDT) is True
    assert is_relevant_headline("Amazon enters open-weight AI race with first frontier model", AssetSymbol.BTCUSDT) is False


def test_bug02_03_04_xau_exit_v7_and_yearly_math_consistency() -> None:
    eng = MultiYearBacktestEngine()
    res = eng.run(
        MultiYearBacktestRequest(
            asset="XAU/USD",
            timeframe="4h",
            start_date="2021-12-01",
            end_date="2026-12-01",
            capital=CapitalConfig(
                initial_balance=10_000_000.0,
                currency="IDR",
                risk_per_trade_pct=1.0,
                account_type="CENT_NANO",
                allow_micro_lot_override=True,
            ),
            walk_forward=True,
        )
    )
    s = res.summary
    assert s.net_return_pct > 80.0
    assert s.expectancy_r >= 0.25
    assert s.max_drawdown_pct <= 12.0
    # BUG-03: 2025 must be positive
    assert s.yearly_breakdown["2025"]["net_return_pct"] > 0.0
    # BUG-04: Sign of Return % must ALWAYS match sign of Net PnL IDR
    for yr, info in s.yearly_breakdown.items():
        if info["net_pnl_idr"] > 0:
            assert info["net_return_pct"] > 0.0, f"Year {yr} PnL positive but Return negative!"
        elif info["net_pnl_idr"] < 0:
            assert info["net_return_pct"] < 0.0, f"Year {yr} PnL negative but Return positive!"
    # BUG-06: Loss autopsy summary + scatter points populated
    assert "scatter_points" in res.loss_autopsy_summary
    assert len(res.loss_autopsy_summary["scatter_points"]) > 0


def test_btc_alpha_v2_plus_and_real_money_broker_safety_lock(monkeypatch: pytest.MonkeyPatch) -> None:
    assert BTCAlphaV2Plus.btc_enable_sweep_recovery is False

    # Safety lock: defaults strictly to PaperBrokerAdapter even if keys are absent
    monkeypatch.delenv("EXECUTION_MODE", raising=False)
    monkeypatch.delenv("LIVE_TRADING_CONFIRMED", raising=False)
    assert isinstance(create_execution_adapter(AssetSymbol.BTCUSDT), PaperBrokerAdapter)
    assert isinstance(create_execution_adapter(AssetSymbol.XAUUSD), PaperBrokerAdapter)

    # Even if EXECUTION_MODE=LIVE without LIVE_TRADING_CONFIRMED=YES -> STILL PaperBrokerAdapter
    monkeypatch.setenv("EXECUTION_MODE", "LIVE")
    monkeypatch.setenv("LIVE_TRADING_CONFIRMED", "NO")
    monkeypatch.setenv("GATEIO_API_KEY", "test_key")
    monkeypatch.setenv("GATEIO_API_SECRET", "test_secret")
    assert isinstance(create_execution_adapter(AssetSymbol.BTCUSDT), PaperBrokerAdapter)

    # Armed LIVE + CONFIRMED=YES + valid keys -> instantiates real-money adapters
    monkeypatch.setenv("LIVE_TRADING_CONFIRMED", "YES")
    monkeypatch.setenv("OANDA_API_KEY", "oanda_key")
    monkeypatch.setenv("OANDA_ACCOUNT_ID", "101-001-123456-001")
    btc_live = create_execution_adapter(AssetSymbol.BTCUSDT)
    xau_live = create_execution_adapter(AssetSymbol.XAUUSD)
    assert isinstance(btc_live, GateIOFuturesLiveAdapter)
    assert isinstance(xau_live, OandaV20LiveAdapter)
    # Verify Gate.io HMAC-SHA512 request signing works cleanly
    headers = btc_live._sign_headers("POST", "/futures/usdt/orders", "", '{"contract":"BTC_USDT"}')
    assert len(headers["SIGN"]) == 128

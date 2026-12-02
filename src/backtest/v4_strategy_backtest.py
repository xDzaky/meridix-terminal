"""v4 Decoupled Strategy Backtest Runner (`src/backtest/v4_strategy_backtest.py`).

Runs `XAUAlphaV2` and `BTCAlphaV2` through the EXACT same `SingleEngineCoordinator`
+ `SimulatedBrokerAdapter` kernel used in Paper/Live mode, over real 2025-01-01 -> 2026-12-02
historical market data + Point-in-Time FRED Macro.
"""

from __future__ import annotations

import asyncio
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import numpy as np
import pandas as pd
from scipy.stats import spearmanr

from src.core.schemas import AssetSymbol, CapitalConfig, OHLCVBar
from src.data_lake.loader_duckdb import HistoricalDataLake, get_data_lake
from src.live.adapters import SimulatedBrokerAdapter
from src.live.daemon import SingleEngineCoordinator
from src.live.state_store import LiveStateStore
from src.quant.quant_alpha_v4 import load_fred_macro_pit
from src.strategies.btc_alpha_v2 import BTCAlphaV2
from src.strategies.xau_alpha_v2 import XAUAlphaV2


@dataclass
class V4BacktestReport:
    asset: str
    strategy_name: str
    period: str
    bars_evaluated: int
    initial_idr: float
    final_idr: float
    net_return_pct: float
    total_trades: int
    win_rate_pct: float
    bep_rate_pct: float
    profit_factor: float
    expectancy_r: float
    sharpe_ratio: float
    max_drawdown_pct: float
    rank_ic: float
    setup_counts: dict[str, int] = field(default_factory=dict)
    yearly_breakdown: dict[str, dict[str, Any]] = field(default_factory=dict)


async def run_v4_strategy_backtest(
    asset: AssetSymbol,
    start_date: str = "2025-01-01",
    end_date: str = "2026-12-02",
    timeframe: str = "1h",
    initial_balance_idr: float = 10_000_000.0,
    usd_idr_rate: float = 16_000.0,
    risk_per_trade_pct: float = 1.0,
    data_lake: HistoricalDataLake | None = None,
) -> V4BacktestReport:
    lake = data_lake or get_data_lake()
    # Include 2-month warmup before start_date so 200-EMA & 14d realized vol are fully warm on day 1
    warmup_dt = (pd.Timestamp(start_date, tz="UTC") - pd.Timedelta(days=60)).strftime("%Y-%m-%d")
    df, _ = lake.load_dataframe(asset, timeframe=timeframe, start_date=warmup_dt, end_date=end_date)
    macro_arr = load_fred_macro_pit(df["timestamp_utc"], asset)

    # Convert to canonical OHLCVBar list
    bars: list[OHLCVBar] = []
    for row in df.itertuples(index=False):
        ts = row.timestamp_utc.to_pydatetime() if isinstance(row.timestamp_utc, pd.Timestamp) else datetime.fromisoformat(str(row.timestamp_utc))
        vol = max(float(row.volume), 1.0)
        buy_share = 0.56 if float(row.close) >= float(row.open) else 0.44
        bars.append(
            OHLCVBar(
                timestamp_utc=ts,
                asset=asset,
                timeframe=timeframe.upper(),
                open=float(row.open),
                high=float(row.high),
                low=float(row.low),
                close=float(row.close),
                volume=vol,
                taker_buy_volume=vol * buy_share,
                taker_sell_volume=vol * (1.0 - buy_share),
                open_interest=19_000_000_000.0 if asset == AssetSymbol.BTCUSDT else 480_000.0,
                funding_rate=0.0001 if asset == AssetSymbol.BTCUSDT else None,
                is_closed=True,
            )
        )

    eval_start_ts = pd.Timestamp(start_date, tz="UTC")
    start_idx = 0
    for idx, b in enumerate(bars):
        if pd.Timestamp(b.timestamp_utc) >= eval_start_ts:
            start_idx = max(idx, 200)
            break

    strategy = XAUAlphaV2() if asset == AssetSymbol.XAUUSD else BTCAlphaV2()
    adapter = SimulatedBrokerAdapter()
    store = LiveStateStore(":memory:")
    cap_cfg = CapitalConfig(
        initial_balance=initial_balance_idr,
        currency="IDR",
        usd_idr_rate=usd_idr_rate,
        risk_per_trade_pct=risk_per_trade_pct,
        max_daily_loss_pct=3.0,
        max_trades_per_day=5,
        allow_micro_lot_override=True,
    )
    coord = SingleEngineCoordinator(
        strategy=strategy,
        adapter=adapter,
        state_store=store,
        capital_config=cap_cfg,
        record_parity=False,
    )
    coord.load_warmup_bars(bars[:start_idx])

    scores: list[float] = []
    eval_closes: list[float] = []
    daily_eq: dict[str, float] = {}
    yearly_eq_start: dict[str, float] = {}
    yearly_eq_end: dict[str, float] = {}
    setup_counts: dict[str, int] = defaultdict(int)
    peak_usd = coord.sizer.initial_equity_usd
    max_dd = 0.0

    for i in range(start_idx, len(bars)):
        b = bars[i]
        sig = await coord.process_closed_bar(b, macro_score=float(macro_arr[i]))
        scores.append(sig.score)
        eval_closes.append(b.close)
        if sig.action in ("LONG", "SHORT"):
            setup_counts[sig.setup_name] += 1

        eq = coord.sizer.current_equity_usd
        peak_usd = max(peak_usd, eq)
        max_dd = max(max_dd, (peak_usd - eq) / max(peak_usd, 1e-6) * 100.0)
        day_k = b.timestamp_utc.strftime("%Y-%m-%d")
        yr_k = str(b.timestamp_utc.year)
        daily_eq[day_k] = eq
        if yr_k not in yearly_eq_start:
            yearly_eq_start[yr_k] = eq
        yearly_eq_end[yr_k] = eq

    # Flatten any open position at end of period
    open_p = store.get_open_position(asset.value)
    if open_p is not None and bars:
        pnl = await adapter.flatten_position(asset.value, bars[-1].close)
        open_p.realized_pnl_usd += pnl
        open_p.remaining_qty = 0.0
        open_p.state = "CLOSED"
        open_p.exit_reason = "END_OF_BACKTEST"
        store.save_position(open_p)
        coord.sizer.record_trade_closed(open_p.realized_pnl_usd, bars[-1].timestamp_utc)
        yr_k = str(bars[-1].timestamp_utc.year)
        yearly_eq_end[yr_k] = coord.sizer.current_equity_usd

    all_pos = store.get_all_positions(asset.value)
    closed_pos = [p for p in all_pos if p.state == "CLOSED"]
    n_trades = len(closed_pos)
    wins = [p for p in closed_pos if p.realized_pnl_usd > 0.0]
    losses = [p for p in closed_pos if p.realized_pnl_usd < 0.0]
    bep_hits = [p for p in closed_pos if p.current_sl == p.bep_price or p.exit_reason in ("BEP", "TP1_TP2", "TRAILING_STOP")]
    gw = sum(p.realized_pnl_usd for p in wins)
    gl = abs(sum(p.realized_pnl_usd for p in losses))
    pf = (gw / gl) if gl > 1e-6 else (5.0 if gw > 0 else 0.0)
    r_vals = [p.realized_pnl_usd / max(p.risk_dist * p.initial_qty, 1e-6) for p in closed_pos]

    # Annualized Sharpe from daily equity
    eq_vals = np.array(list(daily_eq.values()), dtype=np.float64)
    sharpe = 0.0
    if len(eq_vals) >= 5:
        rets = np.diff(eq_vals) / np.maximum(eq_vals[:-1], 1e-6)
        std = float(np.std(rets, ddof=1))
        if std > 1e-9:
            sharpe = float((np.mean(rets) / std) * np.sqrt(252.0))

    # RankIC (24-bar horizon)
    rank_ic = 0.0
    if len(scores) > 30:
        s_arr = np.array(scores[:-24], dtype=np.float64)
        c_arr = np.array(eval_closes, dtype=np.float64)
        fwd = (c_arr[24:] - c_arr[:-24]) / np.maximum(c_arr[:-24], 1e-6)
        if np.std(s_arr) > 1e-9 and np.std(fwd) > 1e-9:
            c_val, _ = spearmanr(s_arr, fwd)
            rank_ic = 0.0 if np.isnan(c_val) else float(c_val)

    # Yearly breakdown
    yearly: dict[str, dict[str, Any]] = {}
    for yr in sorted(yearly_eq_start.keys()):
        yp = [p for p in closed_pos if p.opened_utc.startswith(yr)]
        yw = [p for p in yp if p.realized_pnl_usd > 0]
        ygw = sum(p.realized_pnl_usd for p in yw)
        ygl = abs(sum(p.realized_pnl_usd for p in yp if p.realized_pnl_usd < 0))
        yret = (yearly_eq_end[yr] - yearly_eq_start[yr]) / max(yearly_eq_start[yr], 1e-6) * 100.0
        yearly[yr] = {
            "trades": len(yp),
            "win_rate_pct": round(len(yw) / len(yp) * 100.0, 1) if yp else 0.0,
            "net_return_pct": round(yret, 2),
            "profit_factor": round(min((ygw / ygl) if ygl > 1e-6 else (3.0 if ygw > 0 else 0.0), 9.99), 2),
            "net_pnl_idr": round(sum(p.realized_pnl_usd for p in yp) * usd_idr_rate, 0),
        }

    store.close()
    final_idr = round(coord.sizer.current_equity_idr, 0)
    net_ret = round(((final_idr - initial_balance_idr) / initial_balance_idr) * 100.0, 2)

    return V4BacktestReport(
        asset=asset.value,
        strategy_name=strategy.__class__.__name__,
        period=f"{start_date} -> {end_date}",
        bars_evaluated=len(bars) - start_idx,
        initial_idr=initial_balance_idr,
        final_idr=final_idr,
        net_return_pct=net_ret,
        total_trades=n_trades,
        win_rate_pct=round(len(wins) / n_trades * 100.0, 2) if n_trades else 0.0,
        bep_rate_pct=round(len(bep_hits) / n_trades * 100.0, 2) if n_trades else 0.0,
        profit_factor=round(min(pf, 9.99), 2),
        expectancy_r=round(float(np.mean(r_vals)) if r_vals else 0.0, 3),
        sharpe_ratio=round(sharpe, 2),
        max_drawdown_pct=round(max_dd, 2),
        rank_ic=round(rank_ic, 4),
        setup_counts=dict(setup_counts),
        yearly_breakdown=yearly,
    )


def main() -> None:
    async def _run() -> None:
        reports = []
        for asset in (AssetSymbol.XAUUSD, AssetSymbol.BTCUSDT):
            r = await run_v4_strategy_backtest(
                asset=asset,
                start_date="2025-01-01",
                end_date="2026-12-02",
                timeframe="1h",
                initial_balance_idr=10_000_000.0,
                risk_per_trade_pct=1.0,
            )
            reports.append(r)
            print(f"=== {r.asset} [{r.strategy_name}] ({r.period}, {r.bars_evaluated} bars) ===")
            print(f"  Rp{r.initial_idr:,.0f} -> Rp{r.final_idr:,.0f} ({r.net_return_pct:+.2f}%) | Trades={r.total_trades} | Setups={r.setup_counts}")
            print(f"  WR={r.win_rate_pct}% | BEP/Pos={r.bep_rate_pct}% | PF={r.profit_factor} | E[R]={r.expectancy_r:+.3f}R | Sharpe={r.sharpe_ratio} | MaxDD={r.max_drawdown_pct}% | RankIC={r.rank_ic:+.4f}")
            for yr, info in r.yearly_breakdown.items():
                print(f"    {yr}: trades={info['trades']} wr={info['win_rate_pct']}% ret={info['net_return_pct']:+.2f}% pf={info['profit_factor']} pnl=Rp{info['net_pnl_idr']:,.0f}")

        comb = 0.5 * reports[0].final_idr + 0.5 * reports[1].final_idr
        print(f"=== COMBINED 50/50 PORTFOLIO: Rp10,000,000 -> Rp{comb:,.0f} ({(comb - 10_000_000.0)/100_000.0:+.2f}%) ===")

    asyncio.run(_run())


if __name__ == "__main__":
    main()

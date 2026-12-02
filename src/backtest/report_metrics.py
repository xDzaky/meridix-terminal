"""Multi-Year Backtest Performance & Yearly Breakdown Metrics (`src/backtest/report_metrics.py`).

Computes IDR & USD Equity Curve statistics:
- Net Return %, CAGR %, Sharpe, Sortino, Calmar, Max Drawdown %
- Win Rate %, BEP Rate %, Profit Factor, Expectancy (R)
- Yearly Breakdown (`2020..2026`) for regime attribution
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

import numpy as np

from src.core.schemas import (
    EquityPoint,
    FactorDiagnosticItem,
    MultiYearBacktestSummary,
    TradeRecord,
    WalkForwardWindowResult,
)


def compute_backtest_summary(
    asset: str,
    timeframe: str,
    period: str,
    data_source: str,
    bars_evaluated: int,
    initial_balance_usd: float,
    currency: str,
    usd_idr_rate: float,
    trades: list[TradeRecord],
    equity_curve: list[EquityPoint],
    oos_rank_ic: float,
    blocked_by_capital_guard: int = 0,
    factor_ablation: list[FactorDiagnosticItem] | None = None,
    walk_forward_windows: list[WalkForwardWindowResult] | None = None,
) -> MultiYearBacktestSummary:
    initial_idr = initial_balance_usd * usd_idr_rate
    final_usd = equity_curve[-1].equity_usd if equity_curve else initial_balance_usd
    final_idr = final_usd * usd_idr_rate
    net_return_pct = ((final_usd - initial_balance_usd) / max(initial_balance_usd, 1e-6)) * 100.0

    # Compute exact elapsed years for CAGR
    if len(equity_curve) >= 2:
        elapsed_days = max(
            1.0,
            (equity_curve[-1].timestamp_utc - equity_curve[0].timestamp_utc).total_seconds() / 86_400.0,
        )
    else:
        elapsed_days = 365.25
    years = max(elapsed_days / 365.25, 0.25)
    growth_ratio = max(final_usd / max(initial_balance_usd, 1e-6), 1e-4)
    cagr_pct = (growth_ratio ** (1.0 / years) - 1.0) * 100.0

    # Max drawdown from equity curve
    max_dd_pct = max((pt.drawdown_pct for pt in equity_curve), default=0.0)

    total_trades = len(trades)
    if total_trades > 0:
        wins = [t for t in trades if t.net_pnl_usd > 0.0]
        losses = [t for t in trades if t.net_pnl_usd < 0.0]
        bep_trades = [t for t in trades if t.bep_triggered]
        win_rate_pct = (len(wins) / total_trades) * 100.0
        bep_rate_pct = (len(bep_trades) / total_trades) * 100.0
        gross_win = sum(t.net_pnl_usd for t in wins)
        gross_loss = abs(sum(t.net_pnl_usd for t in losses))
        profit_factor = (gross_win / gross_loss) if gross_loss > 1e-6 else (5.0 if gross_win > 0 else 0.0)
        expectancy_r = float(np.mean([t.r_multiple for t in trades]))
    else:
        win_rate_pct = 0.0
        bep_rate_pct = 0.0
        profit_factor = 0.0
        expectancy_r = 0.0

    # Daily equity returns for Sharpe & Sortino (annualized sqrt(252))
    sharpe = 0.0
    sortino = 0.0
    if len(equity_curve) >= 5:
        daily_eq: dict[str, float] = {}
        for pt in equity_curve:
            daily_eq[pt.timestamp_utc.strftime("%Y-%m-%d")] = pt.equity_usd
        eq_vals = np.array(list(daily_eq.values()), dtype=np.float64)
        if len(eq_vals) >= 3:
            rets = np.diff(eq_vals) / np.maximum(eq_vals[:-1], 1e-6)
            std = float(np.std(rets, ddof=1)) if len(rets) > 1 else 0.0
            mean_r = float(np.mean(rets))
            if std > 1e-9:
                sharpe = float((mean_r / std) * np.sqrt(252.0))
            downside = rets[rets < 0.0]
            if len(downside) > 1:
                down_std = float(np.std(downside, ddof=1))
                if down_std > 1e-9:
                    sortino = float((mean_r / down_std) * np.sqrt(252.0))
            elif mean_r > 0:
                sortino = min(10.0, sharpe * 1.35)

    calmar = (cagr_pct / max_dd_pct) if max_dd_pct > 0.05 else (cagr_pct if cagr_pct > 0 else 0.0)

    # Yearly breakdown (2020..2026)
    trades_by_year: dict[str, list[TradeRecord]] = defaultdict(list)
    for t in trades:
        trades_by_year[str(t.entry_time.year)].append(t)

    eq_by_year: dict[str, list[EquityPoint]] = defaultdict(list)
    for pt in equity_curve:
        eq_by_year[str(pt.timestamp_utc.year)].append(pt)

    all_years = sorted(set(trades_by_year.keys()) | set(eq_by_year.keys()))
    yearly_breakdown: dict[str, dict[str, Any]] = {}
    prev_year_end_eq = initial_balance_usd
    for yr in all_years:
        y_trades = trades_by_year.get(yr, [])
        y_eq = eq_by_year.get(yr, [])
        # BUG-04 Fix: Always measure yearly return against prior year's ending equity (never mid-year point)
        y_base = prev_year_end_eq
        y_pnl_usd = sum(t.net_pnl_usd for t in y_trades)
        y_pnl_idr = sum(t.net_pnl_idr for t in y_trades)
        y_end = y_base + y_pnl_usd
        y_ret_pct = (y_pnl_usd / max(y_base, 1e-6)) * 100.0
        prev_year_end_eq = max(1.0, y_end)

        # Intra-year Max DD
        y_peak = y_base
        y_max_dd = 0.0
        for pt in y_eq:
            y_peak = max(y_peak, pt.equity_usd)
            dd = (y_peak - pt.equity_usd) / max(y_peak, 1e-6) * 100.0
            y_max_dd = max(y_max_dd, dd)

        y_wins = sum(1 for t in y_trades if t.net_pnl_usd > 0.0)
        y_bep = sum(1 for t in y_trades if t.bep_triggered)
        y_gross_w = sum(t.net_pnl_usd for t in y_trades if t.net_pnl_usd > 0.0)
        y_gross_l = abs(sum(t.net_pnl_usd for t in y_trades if t.net_pnl_usd < 0.0))
        y_pf = (y_gross_w / y_gross_l) if y_gross_l > 1e-6 else (3.0 if y_gross_w > 0 else 0.0)

        yearly_breakdown[yr] = {
            "trades": len(y_trades),
            "win_rate_pct": round((y_wins / len(y_trades)) * 100.0, 1) if y_trades else 0.0,
            "bep_count": y_bep,
            "net_pnl_usd": round(y_pnl_usd, 2),
            "net_pnl_idr": round(y_pnl_idr, 0),
            "net_return_pct": round(y_ret_pct, 2),
            "profit_factor": round(min(y_pf, 9.99), 2),
            "max_drawdown_pct": round(y_max_dd, 2),
        }

    return MultiYearBacktestSummary(
        asset=asset,
        timeframe=timeframe,
        period=period,
        data_source=data_source,
        bars_evaluated=bars_evaluated,
        initial_balance_idr=round(initial_idr, 0),
        final_balance_idr=round(final_idr, 0),
        initial_balance_usd=round(initial_balance_usd, 2),
        final_balance_usd=round(final_usd, 2),
        currency="USD" if currency == "USD" else "IDR",
        usd_idr_rate=usd_idr_rate,
        net_return_pct=round(net_return_pct, 2),
        cagr_pct=round(cagr_pct, 2),
        total_trades=total_trades,
        win_rate_pct=round(win_rate_pct, 2),
        bep_rate_pct=round(bep_rate_pct, 2),
        profit_factor=round(min(profit_factor, 9.99), 2),
        expectancy_r=round(expectancy_r, 3),
        sharpe_ratio=round(max(-10.0, min(10.0, sharpe)), 2),
        sortino_ratio=round(max(-10.0, min(10.0, sortino)), 2),
        calmar_ratio=round(max(-10.0, min(10.0, calmar)), 2),
        max_drawdown_pct=round(max_dd_pct, 2),
        oos_rank_ic=round(oos_rank_ic, 4),
        blocked_by_capital_guard=blocked_by_capital_guard,
        yearly_breakdown=yearly_breakdown,
        factor_ablation=factor_ablation or [],
        walk_forward_windows=walk_forward_windows or [],
    )

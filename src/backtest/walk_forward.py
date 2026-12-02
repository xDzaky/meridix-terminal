"""Rolling Walk-Forward Analysis (`12m IS / 3m OOS`) & Factor Ablation (`src/backtest/walk_forward.py`).

Implements PRD v3 Section 5.2:
- Rolling windows: 12 months In-Sample (threshold calibration) -> 3 months Out-of-Sample
  (strictly unseen execution), stepped forward every 3 months through 2026.
- Reports combined Out-of-Sample (OOS) equity curve, trades, RankIC, and per-window metrics.
"""

from __future__ import annotations

from datetime import timedelta

import numpy as np

from src.backtest.diagnostics import run_factor_ablation_diagnostics
from src.backtest.multiyear_engine import (
    PrecomputedFeatures,
    _build_loss_autopsy_summary,
    _downsample_chart_bars,
    compute_rank_ic,
    simulate_slice,
)
from src.backtest.report_metrics import compute_backtest_summary
from src.core.schemas import (
    AssetSymbol,
    EquityPoint,
    MultiYearBacktestRequest,
    MultiYearBacktestResponse,
    TradeRecord,
    WalkForwardWindowResult,
)
from src.execution.capital_sizer import CapitalSizer
from src.execution.position_manager import PositionManager

IS_CANDIDATE_THRESHOLDS = (0.30, 0.36, 0.44)


def _calibrate_is_threshold(
    features: PrecomputedFeatures,
    asset: AssetSymbol,
    is_start: int,
    is_end: int,
    request: MultiYearBacktestRequest,
) -> float:
    """Select entry threshold on In-Sample slice maximizing expectancy * sqrt(trades)."""
    best_th = 0.36
    best_obj = -1e9
    for th in IS_CANDIDATE_THRESHOLDS:
        trial_sizer = CapitalSizer(request.capital)
        trial_mgr = PositionManager(request.bep_rules)
        trades, _, _ = simulate_slice(
            features=features,
            asset=asset,
            start_idx=is_start,
            end_idx=is_end,
            sizer=trial_sizer,
            pos_mgr=trial_mgr,
            entry_threshold=th,
        )
        if len(trades) < 3:
            continue
        mean_r = float(np.mean([t.r_multiple for t in trades]))
        obj = mean_r * np.sqrt(len(trades))
        if obj > best_obj:
            best_obj = obj
            best_th = th
    return best_th


def run_walk_forward_backtest(
    features: PrecomputedFeatures,
    request: MultiYearBacktestRequest,
    source_tag: str,
    warmup: int = 60,
) -> MultiYearBacktestResponse:
    """Execute rolling 12m IS / 3m OOS walk-forward validation across the full dataset."""
    asset = AssetSymbol(request.asset)
    bars = features.bars
    n = len(bars)

    first_ts = bars[warmup].timestamp_utc
    last_ts = bars[-1].timestamp_utc
    total_days = (last_ts - first_ts).total_seconds() / 86_400.0

    # If range < 15 months, use 60/40 single IS/OOS split so short ranges still work cleanly
    is_days = 365 if total_days >= 455 else max(60, int(total_days * 0.55))
    oos_days = 90 if total_days >= 455 else max(30, int(total_days * 0.45))

    # Map timestamps to indices once for O(log N) window slicing
    ts_epochs = np.array([b.timestamp_utc.timestamp() for b in bars], dtype=np.float64)

    oos_sizer = CapitalSizer(request.capital)
    oos_mgr = PositionManager(request.bep_rules)

    all_oos_trades: list[TradeRecord] = []
    all_oos_equity: list[EquityPoint] = []
    windows: list[WalkForwardWindowResult] = []
    oos_scores_parts: list[np.ndarray] = []
    oos_closes_parts: list[np.ndarray] = []
    oos_factor_parts: dict[str, list[np.ndarray]] = {k: [] for k in features.factor_scores}

    cur_is_start_dt = first_ts
    window_id = 1
    next_trade_id = 1

    while True:
        cur_is_end_dt = cur_is_start_dt + timedelta(days=is_days)
        cur_oos_end_dt = cur_is_end_dt + timedelta(days=oos_days)
        if cur_is_end_dt >= last_ts:
            break

        is_start_idx = max(warmup, int(np.searchsorted(ts_epochs, cur_is_start_dt.timestamp())))
        is_end_idx = int(np.searchsorted(ts_epochs, cur_is_end_dt.timestamp()))
        oos_end_idx = min(n, int(np.searchsorted(ts_epochs, cur_oos_end_dt.timestamp())))

        if oos_end_idx - is_end_idx < 15:
            break

        best_th = _calibrate_is_threshold(features, asset, is_start_idx, is_end_idx, request)
        eq_before = oos_sizer.current_equity_usd

        w_trades, w_eq, next_trade_id = simulate_slice(
            features=features,
            asset=asset,
            start_idx=is_end_idx,
            end_idx=oos_end_idx,
            sizer=oos_sizer,
            pos_mgr=oos_mgr,
            entry_threshold=best_th,
            trade_id_start=next_trade_id,
        )

        eq_after = oos_sizer.current_equity_usd
        w_ret_pct = ((eq_after - eq_before) / max(eq_before, 1e-6)) * 100.0
        w_wins = sum(1 for t in w_trades if t.net_pnl_usd > 0.0)
        w_wr = (w_wins / len(w_trades)) * 100.0 if w_trades else 0.0
        w_gw = sum(t.net_pnl_usd for t in w_trades if t.net_pnl_usd > 0.0)
        w_gl = abs(sum(t.net_pnl_usd for t in w_trades if t.net_pnl_usd < 0.0))
        w_pf = (w_gw / w_gl) if w_gl > 1e-6 else (3.0 if w_gw > 0 else 0.0)

        w_scores = features.composite_scores[is_end_idx:oos_end_idx]
        w_closes = features.closes[is_end_idx:oos_end_idx]
        w_ic = compute_rank_ic(w_scores, w_closes, horizon=12)

        windows.append(
            WalkForwardWindowResult(
                window_id=window_id,
                is_start=cur_is_start_dt.strftime("%Y-%m-%d"),
                is_end=cur_is_end_dt.strftime("%Y-%m-%d"),
                oos_start=cur_is_end_dt.strftime("%Y-%m-%d"),
                oos_end=min(cur_oos_end_dt, last_ts).strftime("%Y-%m-%d"),
                oos_trades=len(w_trades),
                oos_net_return_pct=round(w_ret_pct, 2),
                oos_win_rate_pct=round(w_wr, 1),
                oos_profit_factor=round(min(w_pf, 9.99), 2),
                oos_rank_ic=round(w_ic, 4),
            )
        )

        all_oos_trades.extend(w_trades)
        all_oos_equity.extend(w_eq)
        oos_scores_parts.append(w_scores)
        oos_closes_parts.append(w_closes)
        for fk, farr in features.factor_scores.items():
            oos_factor_parts[fk].append(farr[is_end_idx:oos_end_idx])

        window_id += 1
        cur_is_start_dt = cur_is_start_dt + timedelta(days=oos_days)

    if oos_scores_parts:
        concat_scores = np.concatenate(oos_scores_parts)
        concat_closes = np.concatenate(oos_closes_parts)
        oos_ic = compute_rank_ic(concat_scores, concat_closes, horizon=12)
        ablation = run_factor_ablation_diagnostics(
            {k: np.concatenate(v).tolist() for k, v in oos_factor_parts.items()},
            concat_closes.tolist(),
        )
    else:
        oos_ic = 0.0
        ablation = []

    period = f"{request.start_date} -> {request.end_date} (WFA 12m IS / 3m OOS)"
    summary = compute_backtest_summary(
        asset=asset.value,
        timeframe=request.timeframe,
        period=period,
        data_source=source_tag,
        bars_evaluated=n,
        initial_balance_usd=oos_sizer.initial_equity_usd,
        currency=request.capital.currency,
        usd_idr_rate=request.capital.usd_idr_rate,
        trades=all_oos_trades,
        equity_curve=all_oos_equity,
        oos_rank_ic=oos_ic,
        blocked_by_capital_guard=oos_sizer.blocked_by_capital_guard,
        factor_ablation=ablation,
        walk_forward_windows=windows,
    )
    return MultiYearBacktestResponse(
        summary=summary,
        equity_curve=all_oos_equity,
        trades=all_oos_trades,
        chart_bars=_downsample_chart_bars(bars[warmup:]),
        loss_autopsy_summary=_build_loss_autopsy_summary(asset, all_oos_trades, features),
    )

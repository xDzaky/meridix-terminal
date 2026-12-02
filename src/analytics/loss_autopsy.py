"""Automated Stop-Loss Autopsy Engine (`src/analytics/loss_autopsy.py`).

Implements PRD v5 Section 1.1 & 1.2:
- Computes MAE_R, MFE_R, and Post-SL Counterfactual MFE (12 bars after SL)
- Classifies every trade into the 5 failure taxonomy buckets:
  `WIN_OR_BEP`, `SL_WICK_STOPHUNT`, `SL_PROFIT_GIVEBACK`, `SL_ADVERSE_REGIME`, `SL_SPREAD_OR_SHOCK`
- Aggregates actionable calibration insights for the Backtest Lab UI and Meta-Labeler training.
"""

from __future__ import annotations

from collections import Counter
from typing import Any, Literal

import numpy as np

from src.core.schemas import LossAutopsyRecord


def analyze_trade_excursion(
    trade_id: int,
    asset: Literal["XAU/USD", "BTC/USDT"],
    setup_name: str,
    side: Literal["LONG", "SHORT"],
    exit_reason: str,
    entry_price: float,
    sl_price: float,
    realized_r: float,
    highs_during: np.ndarray,
    lows_during: np.ndarray,
    highs_post_12: np.ndarray,
    lows_post_12: np.ndarray,
    entry_features: dict[str, float] | None = None,
    spread_multiple: float = 1.0,
    minutes_to_news: float = 999.0,
) -> LossAutopsyRecord:
    """Compute exact MAE_R, MFE_R, Post-SL Counterfactual MFE_12, and taxonomy bucket."""
    direction = 1.0 if side == "LONG" else -1.0
    risk_dist = max(abs(entry_price - sl_price), entry_price * 0.0005)

    if len(highs_during) > 0 and len(lows_during) > 0:
        worst_px = float(np.min(lows_during)) if side == "LONG" else float(np.max(highs_during))
        best_px = float(np.max(highs_during)) if side == "LONG" else float(np.min(lows_during))
        mae_r = max(0.0, direction * (entry_price - worst_px) / risk_dist)
        mfe_r = max(0.0, direction * (best_px - entry_price) / risk_dist)
    else:
        mae_r = max(0.0, -realized_r)
        mfe_r = max(0.0, realized_r)

    if len(highs_post_12) > 0 and len(lows_post_12) > 0:
        post_best = float(np.max(highs_post_12)) if side == "LONG" else float(np.min(lows_post_12))
        post_sl_mfe_r = max(0.0, direction * (post_best - entry_price) / risk_dist)
    else:
        post_sl_mfe_r = 0.0

    is_sl = exit_reason.upper() == "SL" and realized_r < 0.0
    if not is_sl:
        bucket: Literal[
            "WIN_OR_BEP",
            "SL_WICK_STOPHUNT",
            "SL_PROFIT_GIVEBACK",
            "SL_ADVERSE_REGIME",
            "SL_SPREAD_OR_SHOCK",
        ] = "WIN_OR_BEP"
        insight = "Trade exited in profit or protected at True BEP."
    elif spread_multiple > 2.5 or minutes_to_news < 45.0:
        bucket = "SL_SPREAD_OR_SHOCK"
        insight = "Expand rollover spread gate or macro news blackout window around this UTC hour."
    elif post_sl_mfe_r >= 1.5:
        bucket = "SL_WICK_STOPHUNT"
        insight = "Direction was right but SL was swept; activate RETEST_AFTER_SWEEP or widen SL to 85th-pct winning MAE."
    elif mfe_r >= 0.85:
        bucket = "SL_PROFIT_GIVEBACK"
        insight = "Floating profit >= +0.85R reversed into SL; lower BEP_ARMED trigger or bank partial TP1 earlier."
    elif mfe_r < 0.25 and post_sl_mfe_r < 0.50:
        bucket = "SL_ADVERSE_REGIME"
        insight = "Immediate adverse selection; label=0 in Meta-Labeler to veto this regime cluster (or fade if >72% SL)."
    else:
        bucket = "SL_ADVERSE_REGIME"
        insight = "Unfavorable continuation after entry; feed entry vector to Meta-Labeler for probability filtering."

    return LossAutopsyRecord(
        trade_id=trade_id,
        asset=asset,
        setup_name=setup_name,
        exit_reason=exit_reason,
        realized_r=round(realized_r, 3),
        mae_r=round(mae_r, 3),
        mfe_r=round(mfe_r, 3),
        post_sl_mfe_12bars_r=round(post_sl_mfe_r, 3),
        failure_bucket=bucket,
        entry_features={k: round(float(v), 4) for k, v in (entry_features or {}).items()},
        actionable_insight=insight,
    )


def summarize_loss_autopsy(records: list[LossAutopsyRecord]) -> dict[str, Any]:
    """Produce structured SL taxonomy percentages & data-driven calibration recommendations."""
    total = len(records)
    sl_recs = [r for r in records if r.failure_bucket != "WIN_OR_BEP"]
    n_sl = len(sl_recs)
    counts = Counter(r.failure_bucket for r in sl_recs)

    def _pct(key: str) -> float:
        return round((counts[key] / n_sl) * 100.0, 1) if n_sl > 0 else 0.0

    win_maes = [r.mae_r for r in records if r.failure_bucket == "WIN_OR_BEP" and r.mae_r > 0]
    p85_win_mae = round(float(np.percentile(win_maes, 85)), 2) if win_maes else 0.85

    recommendations: list[str] = []
    if _pct("SL_WICK_STOPHUNT") >= 25.0:
        recommendations.append(
            f"Wick Stop-Hunt is {_pct('SL_WICK_STOPHUNT')}% of SLs -> favor RETEST_AFTER_SWEEP or calibrate SL to {p85_win_mae:.2f}R winning MAE."
        )
    if _pct("SL_PROFIT_GIVEBACK") >= 20.0:
        recommendations.append(
            f"Profit Giveback is {_pct('SL_PROFIT_GIVEBACK')}% of SLs -> tighten BEP_ARMED trigger to +0.9R in choppy regimes."
        )
    if _pct("SL_ADVERSE_REGIME") >= 35.0:
        recommendations.append(
            f"Adverse Regime is {_pct('SL_ADVERSE_REGIME')}% of SLs -> enable Meta-Labeling VETO (p_win < 0.48) to filter low-quality entries."
        )
    if _pct("SL_SPREAD_OR_SHOCK") >= 10.0:
        recommendations.append(
            f"Spread/Shock is {_pct('SL_SPREAD_OR_SHOCK')}% of SLs -> enforce strict rollover & macro blackout windows."
        )
    if not recommendations:
        recommendations.append("Loss distribution is balanced; continue scheduled 30-day rolling Walk-Forward checks.")

    return {
        "total_trades": total,
        "total_sl_trades": n_sl,
        "wick_stophunt_pct": _pct("SL_WICK_STOPHUNT"),
        "profit_giveback_pct": _pct("SL_PROFIT_GIVEBACK"),
        "adverse_regime_pct": _pct("SL_ADVERSE_REGIME"),
        "spread_or_shock_pct": _pct("SL_SPREAD_OR_SHOCK"),
        "p85_winning_mae_r": p85_win_mae,
        "counts": dict(counts),
        "recommendations": recommendations,
    }

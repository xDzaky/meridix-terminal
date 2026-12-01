"""ATR-Based Execution Ladder & Dynamic Position Sizing (`src/risk/position_sizer.py`).

Implements PRD Section 6.9:
- Stop-Loss Distance:
  - XAU/USD: 1.5 * ATR_14_H1 (2.0 * ATR during high NY session volatility)
  - BTC/USDT: 2.0 * ATR_14_H1
- Take-Profit Ladder (Minimum R:R >= 1:2):
  - TP1: 1.5 * d_SL (40% position, move SL to breakeven)
  - TP2: 2.5 * d_SL (40% position)
  - TP3: SuperTrend(10,3) on H1/H4 trailing stop (20% position)
- Fixed Fractional Risk r in [0.5%, 1.0%] of equity E
- Cross-Asset Correlation Cap: if rho_30(XAU, BTC) > 0.65 and same-direction open, reduce risk by 30%.
"""

from __future__ import annotations

import numpy as np

from src.core.schemas import AssetSymbol, RiskPlan, SignalDirection


class ATRPositionSizer:
    """Computes deterministic Stop-Loss, Take-Profit ladder, and position quantity."""

    def __init__(
        self,
        default_equity_usd: float = 100_000.0,
        base_risk_pct: float = 0.75,
        correlation_cap_threshold: float = 0.65,
        correlation_penalty_factor: float = 0.70,
    ) -> None:
        self.default_equity_usd = default_equity_usd
        self.base_risk_pct = float(np.clip(base_risk_pct, 0.50, 1.00))
        self.correlation_cap_threshold = correlation_cap_threshold
        self.correlation_penalty_factor = correlation_penalty_factor

    def build_risk_plan(
        self,
        *,
        asset: AssetSymbol,
        direction: SignalDirection,
        entry_price: float,
        atr_14_h1: float,
        account_equity_usd: float | None = None,
        requested_risk_pct: float | None = None,
        high_ny_volatility: bool = False,
        rolling_corr_30d: float = 0.0,
        same_direction_across_assets: bool = False,
        contract_multiplier: float = 1.0,
    ) -> RiskPlan | None:
        """Return RiskPlan for actionable BUY/SELL signals, or None when NEUTRAL."""
        if direction == SignalDirection.NEUTRAL:
            return None

        equity = account_equity_usd if account_equity_usd is not None else self.default_equity_usd
        risk_pct = float(
            np.clip(
                requested_risk_pct if requested_risk_pct is not None else self.base_risk_pct,
                0.50,
                1.00,
            )
        )

        # Strong conviction uses upper risk band (up to 1.0%), standard uses base band
        if requested_risk_pct is None:
            risk_pct = 1.00 if direction in (SignalDirection.STRONG_BUY, SignalDirection.STRONG_SELL) else 0.75

        corr_penalty = False
        if rolling_corr_30d > self.correlation_cap_threshold and same_direction_across_assets:
            risk_pct = round(risk_pct * self.correlation_penalty_factor, 4)
            corr_penalty = True

        safe_atr = max(atr_14_h1, entry_price * 0.001)
        if asset == AssetSymbol.XAUUSD:
            sl_mult = 2.0 if high_ny_volatility else 1.5
            decimals = 2
        else:
            sl_mult = 2.0
            decimals = 2

        d_sl = sl_mult * safe_atr
        is_long = direction in (SignalDirection.BUY, SignalDirection.STRONG_BUY)

        if is_long:
            stop_loss = max(entry_price - d_sl, 0.01)
            tp1 = entry_price + 1.5 * d_sl
            tp2 = entry_price + 2.5 * d_sl
        else:
            stop_loss = entry_price + d_sl
            tp1 = max(entry_price - 1.5 * d_sl, 0.01)
            tp2 = max(entry_price - 2.5 * d_sl, 0.01)

        # Blended R:R across 40% TP1 (1.5R) + 40% TP2 (2.5R) + 20% TP3 runner (est. 3.0R) = 2.2R >= 2.0
        blended_rr = round(0.40 * 1.5 + 0.40 * 2.5 + 0.20 * 3.0, 2)
        risk_dollars = equity * (risk_pct / 100.0)
        qty = risk_dollars / max(d_sl * contract_multiplier, 1e-9)

        return RiskPlan(
            entry_price=round(entry_price, decimals),
            stop_loss=round(stop_loss, decimals),
            take_profit_1=round(tp1, decimals),
            take_profit_2=round(tp2, decimals),
            trailing_stop_rule="SuperTrend(10,3) on H1/H4",
            atr_14=round(safe_atr, decimals),
            risk_reward_ratio=blended_rr,
            suggested_risk_pct=round(float(np.clip(risk_pct, 0.0, 1.0)), 4),
            suggested_position_qty=round(qty, 4),
            tp1_allocation_pct=40.0,
            tp2_allocation_pct=40.0,
            tp3_trailing_pct=20.0,
            correlation_penalty_applied=corr_penalty,
        )

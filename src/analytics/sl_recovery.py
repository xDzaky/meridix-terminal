"""SL-to-Profit Active Recovery Engine (`src/analytics/sl_recovery.py`).

Implements PRD v6 Section 4.1 (Strictly Anti-Martingale, Max 1x Recovery per Price Zone):
1. `SECOND_CHANCE_SWEEP`: Within <= 3 bars of SL, prints `PIN_BAR` or `ENGULFING_VOL` closing back
   into original structure -> 1x re-entry at `0.75x` base risk, SL behind new sweep wick + 0.25*ATR.
   If recovery also hits SL -> zone invalidated for 24 hours.
2. `STRUCTURAL_FLIP`: SL broken by opposite `DISPLACEMENT_FVG` with `RVOL >= 1.8` + macro alignment
   -> flip direction at `0.75x` base risk.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from src.core.schemas import CandlestickSignal, SLRecoveryAction


@dataclass
class PendingSLContext:
    trade_id: int
    side: Literal[1, -1]
    entry_price: float
    sl_price: float
    sl_bar_index: int
    sl_time_utc: datetime
    is_recovery_trade: bool = False


class SLRecoveryEngine:
    """Stateful anti-martingale post-SL recovery manager (max 1x per zone, 24h invalidation)."""

    def __init__(self, max_bars_after_sl: int = 3, recovery_risk_mult: float = 0.75) -> None:
        self.max_bars_after_sl = max_bars_after_sl
        self.recovery_risk_mult = min(0.75, max(0.25, recovery_risk_mult))
        self._pending: PendingSLContext | None = None
        self._invalidated_zones: list[tuple[float, float, datetime]] = []  # (lo, hi, expires_utc)

    def _is_zone_invalidated(self, price: float, now_utc: datetime) -> bool:
        self._invalidated_zones = [z for z in self._invalidated_zones if z[2] > now_utc]
        return any(z[0] <= price <= z[1] for z in self._invalidated_zones)

    def register_stop_loss(
        self,
        trade_id: int,
        side: Literal[1, -1],
        entry_price: float,
        sl_price: float,
        bar_index: int,
        timestamp_utc: datetime,
        was_recovery_trade: bool = False,
        atr_14: float = 10.0,
    ) -> None:
        """Record an SL hit. If it was already a recovery trade, invalidate the zone for 24h."""
        if was_recovery_trade:
            self._pending = None
            band = max(abs(entry_price - sl_price), atr_14)
            self._invalidated_zones.append(
                (min(entry_price, sl_price) - band * 0.5, max(entry_price, sl_price) + band * 0.5, timestamp_utc + timedelta(hours=24))
            )
            return

        self._pending = PendingSLContext(
            trade_id=trade_id,
            side=side,
            entry_price=entry_price,
            sl_price=sl_price,
            sl_bar_index=bar_index,
            sl_time_utc=timestamp_utc,
            is_recovery_trade=False,
        )

    def evaluate_bar(
        self,
        bar_index: int,
        timestamp_utc: datetime,
        bar_high: float,
        bar_low: float,
        bar_close: float,
        atr_14: float,
        candle_sig: CandlestickSignal,
        macro_score: float = 0.0,
    ) -> SLRecoveryAction:
        """Evaluate whether a closed bar triggers SECOND_CHANCE_SWEEP or STRUCTURAL_FLIP."""
        none_action = SLRecoveryAction(
            triggered_by_trade_id=0,
            recovery_type="NONE",
            direction=0,
            risk_multiplier=0.0,
            new_sl_price=0.0,
            reason="NO_PENDING_RECOVERY",
        )
        if self._pending is None:
            return none_action

        elapsed = bar_index - self._pending.sl_bar_index
        if elapsed <= 0 or elapsed > self.max_bars_after_sl:
            if elapsed > self.max_bars_after_sl:
                self._pending = None
            return none_action

        if self._is_zone_invalidated(bar_close, timestamp_utc):
            self._pending = None
            return none_action

        ctx = self._pending
        # 1. Post-Sweep Second-Chance Re-Entry (PIN_BAR or ENGULFING_VOL closing back inside original structure)
        if candle_sig.pattern in ("PIN_BAR", "ENGULFING_VOL") and candle_sig.direction == ctx.side:
            closed_back_inside = (bar_close > ctx.sl_price) if ctx.side == 1 else (bar_close < ctx.sl_price)
            if closed_back_inside:
                new_sl = (
                    round(bar_low - 0.25 * atr_14, 2)
                    if ctx.side == 1
                    else round(bar_high + 0.25 * atr_14, 2)
                )
                self._pending = None
                return SLRecoveryAction(
                    triggered_by_trade_id=ctx.trade_id,
                    recovery_type="SECOND_CHANCE_SWEEP",
                    direction=ctx.side,
                    risk_multiplier=self.recovery_risk_mult,
                    new_sl_price=new_sl,
                    reason=f"Post-sweep {candle_sig.pattern} closed back inside structure within {elapsed} bars.",
                )

        # 2. Displacement Structural Flip (opposite DISPLACEMENT_FVG + RVOL >= 1.8 + macro alignment)
        opp_side: Literal[1, -1] = -1 if ctx.side == 1 else 1
        if (
            candle_sig.pattern == "DISPLACEMENT_FVG"
            and candle_sig.direction == opp_side
            and candle_sig.rvol >= 1.80
            and (macro_score * opp_side >= 0.0)
        ):
            new_sl = (
                round(bar_low - 0.35 * atr_14, 2)
                if opp_side == 1
                else round(bar_high + 0.35 * atr_14, 2)
            )
            self._pending = None
            return SLRecoveryAction(
                triggered_by_trade_id=ctx.trade_id,
                recovery_type="STRUCTURAL_FLIP",
                direction=opp_side,
                risk_multiplier=self.recovery_risk_mult,
                new_sl_price=new_sl,
                reason=f"Opposite DISPLACEMENT_FVG (RVOL={candle_sig.rvol:.2f}) confirmed structural flip.",
            )

        return none_action

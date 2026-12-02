"""Adaptive Trade Lifecycle & True BEP State Machine (`src/execution/position_manager.py`).

Implements PRD v3 Section 3 & Section 5.2:
- True BEP formula incorporating spread + round-trip commission + 0.10 * ATR buffer:
    P_BEP = P_entry + side * (spread_est + 2 * fee_rate * P_entry + bep_atr_buffer * ATR_14)
- 5-State Position Lifecycle:
    OPEN_INITIAL -> BEP_ARMED (40% TP1 + SL to P_BEP) -> TP2_PARTIAL (40% TP2 + SL to +1.0R)
    -> RUNNER_TRAIL (20% trailed by SuperTrend / 2.0*ATR) -> TIME_STOP / CLOSED
- Worst-Case Intrabar Fill Resolution:
    If both TP and SL are touched in the same bar and no 1m sub-bars are supplied,
    conservatively assumes SL hits first.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

from src.core.schemas import (
    AssetSymbol,
    BEPConfig,
    MarketRegime,
    OHLCVBar,
    PositionLifecycleState,
    TradeRecord,
)


def compute_true_bep(
    entry_price: float,
    side: Literal["LONG", "SHORT"],
    atr_14: float,
    spread_bps: float,
    fee_rate_per_side: float,
    bep_atr_buffer: float = 0.10,
) -> float:
    """Compute True Breakeven Price covering round-trip spread, commission, and ATR buffer."""
    direction = 1.0 if side == "LONG" else -1.0
    spread_est = entry_price * (spread_bps / 10_000.0)
    fee_round_trip = 2.0 * fee_rate_per_side * entry_price
    buffer = spread_est + fee_round_trip + bep_atr_buffer * max(atr_14, entry_price * 0.0005)
    return round(entry_price + direction * buffer, 2)


@dataclass
class ManagedPosition:
    trade_id: int
    asset: AssetSymbol
    side: Literal["LONG", "SHORT"]
    regime: MarketRegime
    entry_time: datetime
    entry_price: float
    initial_sl: float
    current_sl: float
    bep_price: float
    tp1_price: float
    tp2_price: float
    atr_at_entry: float
    initial_units: float
    remaining_units: float
    initial_risk_dist: float
    fee_rate_per_side: float
    spread_bps: float
    state: PositionLifecycleState = PositionLifecycleState.OPEN_INITIAL
    bep_triggered: bool = False
    tp1_hit: bool = False
    tp2_hit: bool = False
    bars_held: int = 0
    max_favorable_r: float = 0.0
    peak_price: float = 0.0
    realized_gross_usd: float = 0.0
    realized_fees_usd: float = 0.0
    funding_fees_usd: float = 0.0
    last_exit_price: float = 0.0
    exit_reason: Literal["SL", "BEP", "TP1_TP2", "TRAILING_STOP", "TIME_STOP"] = "SL"
    events: list[str] = field(default_factory=list)

    @property
    def direction(self) -> float:
        return 1.0 if self.side == "LONG" else -1.0

    @property
    def is_closed(self) -> bool:
        return self.state == PositionLifecycleState.CLOSED or self.remaining_units <= 1e-9


class PositionManager:
    """Manages active position transitions with realistic friction and worst-case intrabar fills."""

    def __init__(self, bep_config: BEPConfig | None = None) -> None:
        self.bep_config = bep_config or BEPConfig()

    @staticmethod
    def friction_params(asset: AssetSymbol, timestamp_utc: datetime) -> tuple[float, float]:
        """Return `(spread_bps, fee_rate_per_side)` with 3x rollover spread on XAU 21:00-22:00 UTC."""
        if asset == AssetSymbol.XAUUSD:
            base_spread_bps = 2.5 + 0.5  # spread + slippage
            if timestamp_utc.hour == 21:
                base_spread_bps *= 3.0
            return base_spread_bps, 0.00005  # 0.5 bps/side commission
        # BTC/USDT Perp/Spot: 4 bps maker/taker per side (8 bps round-trip) + 1 bp spread/slippage
        return 1.0, 0.0004

    def open_position(
        self,
        trade_id: int,
        asset: AssetSymbol,
        side: Literal["LONG", "SHORT"],
        regime: MarketRegime,
        entry_time: datetime,
        entry_price: float,
        stop_loss: float,
        atr_14: float,
        units: float,
    ) -> ManagedPosition:
        spread_bps, fee_rate = self.friction_params(asset, entry_time)
        direction = 1.0 if side == "LONG" else -1.0
        # Apply half-spread entry slippage conservatively against the trader
        fill_entry = entry_price * (1.0 + direction * (spread_bps / 20_000.0))
        risk_dist = max(abs(fill_entry - stop_loss), atr_14 * 0.5, fill_entry * 0.001)

        tp1_r = (
            self.bep_config.ranging_trigger_r_multiple
            if regime == MarketRegime.RANGING
            else self.bep_config.trigger_r_multiple
        )
        tp2_r = (
            self.bep_config.ranging_tp2_r_multiple
            if regime == MarketRegime.RANGING
            else self.bep_config.tp2_r_multiple
        )

        tp1_price = round(fill_entry + direction * tp1_r * risk_dist, 2)
        tp2_price = round(fill_entry + direction * tp2_r * risk_dist, 2)
        bep_price = compute_true_bep(
            entry_price=fill_entry,
            side=side,
            atr_14=atr_14,
            spread_bps=spread_bps,
            fee_rate_per_side=fee_rate,
            bep_atr_buffer=self.bep_config.bep_atr_buffer,
        )

        entry_fee = fill_entry * units * fee_rate
        return ManagedPosition(
            trade_id=trade_id,
            asset=asset,
            side=side,
            regime=regime,
            entry_time=entry_time,
            entry_price=round(fill_entry, 2),
            initial_sl=round(stop_loss, 2),
            current_sl=round(stop_loss, 2),
            bep_price=bep_price,
            tp1_price=tp1_price,
            tp2_price=tp2_price,
            atr_at_entry=atr_14,
            initial_units=units,
            remaining_units=units,
            initial_risk_dist=risk_dist,
            fee_rate_per_side=fee_rate,
            spread_bps=spread_bps,
            peak_price=fill_entry,
            realized_fees_usd=entry_fee,
            events=[f"OPEN_INITIAL@{fill_entry:.2f}"],
        )

    def _close_slice(
        self,
        pos: ManagedPosition,
        units_to_close: float,
        exit_price: float,
        timestamp_utc: datetime,
        reason: Literal["SL", "BEP", "TP1_TP2", "TRAILING_STOP", "TIME_STOP"],
        is_final: bool = False,
    ) -> None:
        qty = min(pos.remaining_units, max(0.0, units_to_close))
        if qty <= 1e-12:
            return
        spread_bps, fee_rate = self.friction_params(pos.asset, timestamp_utc)
        # Apply half-spread exit friction against the trader
        fill_exit = exit_price * (1.0 - pos.direction * (spread_bps / 20_000.0))
        gross = pos.direction * (fill_exit - pos.entry_price) * qty
        fee = fill_exit * qty * fee_rate

        pos.realized_gross_usd += gross
        pos.realized_fees_usd += fee
        pos.remaining_units = max(0.0, pos.remaining_units - qty)
        pos.last_exit_price = round(fill_exit, 2)
        if is_final or pos.remaining_units <= 1e-9:
            pos.remaining_units = 0.0
            pos.state = PositionLifecycleState.CLOSED
            pos.exit_reason = reason

    def step_bar(
        self,
        pos: ManagedPosition,
        bar: OHLCVBar,
        atr_14: float,
        supertrend_line: float | None = None,
        ltf_bos_aligned: bool = False,
        sub_bars_1m: list[OHLCVBar] | None = None,
    ) -> bool:
        """Advance position state by one closed bar. Returns True if position closed on this bar."""
        if pos.is_closed:
            return True

        # If 1m sub-bars are available, resolve intrabar fill sequence deterministically
        if sub_bars_1m:
            for sb in sub_bars_1m:
                if self._process_single_ohlc(pos, sb, atr_14, supertrend_line, ltf_bos_aligned=False):
                    return True
            pos.bars_held += 1
            return self._check_time_stop(pos, bar, atr_14)

        closed = self._process_single_ohlc(pos, bar, atr_14, supertrend_line, ltf_bos_aligned=ltf_bos_aligned)
        if closed:
            return True

        pos.bars_held += 1

        # Apply 8-hour BTC perp funding rate if held across 00:00, 08:00, 16:00 UTC
        if pos.asset == AssetSymbol.BTCUSDT and bar.timestamp_utc.hour in {0, 8, 16} and bar.timestamp_utc.minute == 0:
            funding_rate = bar.funding_rate if bar.funding_rate is not None else 0.0001
            # Positive funding paid by LONG, received by SHORT
            pos.funding_fees_usd += pos.direction * funding_rate * (bar.close * pos.remaining_units)

        return self._check_time_stop(pos, bar, atr_14)

    def _process_single_ohlc(
        self,
        pos: ManagedPosition,
        bar: OHLCVBar,
        atr_14: float,
        supertrend_line: float | None,
        ltf_bos_aligned: bool,
    ) -> bool:
        is_long = pos.side == "LONG"

        # Update peak favorable price & MFE in R
        fav_price = bar.high if is_long else bar.low
        if is_long:
            pos.peak_price = max(pos.peak_price, fav_price)
        else:
            pos.peak_price = min(pos.peak_price, fav_price)
        cur_mfe_r = pos.direction * (pos.peak_price - pos.entry_price) / pos.initial_risk_dist
        pos.max_favorable_r = max(pos.max_favorable_r, cur_mfe_r)

        # Check SL hit first (Worst-Case Intrabar Fill Rule: if both SL and TP hit in same bar, SL wins)
        sl_hit = (bar.low <= pos.current_sl) if is_long else (bar.high >= pos.current_sl)
        if sl_hit:
            if pos.state == PositionLifecycleState.RUNNER_TRAIL:
                reason: Literal["SL", "BEP", "TP1_TP2", "TRAILING_STOP", "TIME_STOP"] = "TRAILING_STOP"
            elif pos.bep_triggered:
                reason = "BEP"
            else:
                reason = "SL"
            self._close_slice(pos, pos.remaining_units, pos.current_sl, bar.timestamp_utc, reason, is_final=True)
            pos.events.append(f"{reason}@{pos.current_sl:.2f}")
            return True

        # Check TP1 / BEP_ARMED transition
        tp1_hit = (bar.high >= pos.tp1_price) if is_long else (bar.low <= pos.tp1_price)
        if not pos.tp1_hit and (tp1_hit or (ltf_bos_aligned and cur_mfe_r >= 0.5)):
            pos.tp1_hit = True
            fill_px = pos.tp1_price if tp1_hit else bar.close
            if self.bep_config.partial_close_tp1_pct > 0:
                close_qty = pos.initial_units * self.bep_config.partial_close_tp1_pct
                self._close_slice(pos, close_qty, fill_px, bar.timestamp_utc, "TP1_TP2", is_final=False)
            if self.bep_config.enabled:
                pos.bep_triggered = True
                if is_long:
                    pos.current_sl = max(pos.current_sl, pos.bep_price)
                else:
                    pos.current_sl = min(pos.current_sl, pos.bep_price)
                pos.state = PositionLifecycleState.BEP_ARMED
                pos.events.append(f"BEP_ARMED@{pos.bep_price:.2f}")

        if pos.is_closed:
            return True

        # Check TP2 transition
        tp2_hit = (bar.high >= pos.tp2_price) if is_long else (bar.low <= pos.tp2_price)
        if not pos.tp2_hit and tp2_hit:
            pos.tp2_hit = True
            if pos.regime == MarketRegime.RANGING or not self.bep_config.trailing_enabled:
                # Ranging regime closes 100% of remaining position at TP2
                self._close_slice(pos, pos.remaining_units, pos.tp2_price, bar.timestamp_utc, "TP1_TP2", is_final=True)
                pos.events.append(f"TP2_FULL@{pos.tp2_price:.2f}")
                return True

            # Trending / High-Vol closes 40% at TP2, locks SL at +1.0R, and trails remaining 20%
            close_qty = pos.initial_units * self.bep_config.partial_close_tp2_pct
            self._close_slice(pos, close_qty, pos.tp2_price, bar.timestamp_utc, "TP1_TP2", is_final=False)
            lock_1r = round(pos.entry_price + pos.direction * pos.initial_risk_dist, 2)
            if is_long:
                pos.current_sl = max(pos.current_sl, lock_1r)
            else:
                pos.current_sl = min(pos.current_sl, lock_1r)
            pos.state = PositionLifecycleState.RUNNER_TRAIL
            pos.events.append(f"TP2_PARTIAL@{pos.tp2_price:.2f}->RUNNER_TRAIL")

        if pos.is_closed:
            return True

        # Runner Trailing Stop update
        if pos.state == PositionLifecycleState.RUNNER_TRAIL and self.bep_config.trailing_enabled:
            atr_trail = (
                pos.peak_price - self.bep_config.trailing_atr_mult * atr_14
                if is_long
                else pos.peak_price + self.bep_config.trailing_atr_mult * atr_14
            )
            candidate_sl = atr_trail
            if supertrend_line is not None and supertrend_line > 0:
                if is_long and supertrend_line < bar.close:
                    candidate_sl = max(candidate_sl, supertrend_line)
                elif not is_long and supertrend_line > bar.close:
                    candidate_sl = min(candidate_sl, supertrend_line)
            if is_long:
                pos.current_sl = round(max(pos.current_sl, candidate_sl), 2)
            else:
                pos.current_sl = round(min(pos.current_sl, candidate_sl), 2)

        return False

    def _check_time_stop(self, pos: ManagedPosition, bar: OHLCVBar, atr_14: float) -> bool:
        if pos.is_closed:
            return True

        # XAU rollover protection (20:55 UTC) when stalled
        is_xau_rollover = (
            pos.asset == AssetSymbol.XAUUSD
            and bar.timestamp_utc.hour == 20
            and bar.timestamp_utc.minute >= 45
            and pos.max_favorable_r < 0.5
        )
        time_expired = pos.bars_held >= self.bep_config.time_stop_bars and pos.max_favorable_r < 0.5

        if time_expired or is_xau_rollover:
            self._close_slice(pos, pos.remaining_units, bar.close, bar.timestamp_utc, "TIME_STOP", is_final=True)
            pos.events.append(f"TIME_STOP@{bar.close:.2f}")
            return True
        return False

    def force_close(self, pos: ManagedPosition, bar: OHLCVBar) -> None:
        if not pos.is_closed:
            self._close_slice(pos, pos.remaining_units, bar.close, bar.timestamp_utc, "TIME_STOP", is_final=True)

    @staticmethod
    def to_trade_record(
        pos: ManagedPosition,
        exit_time: datetime,
        equity_after_usd: float,
        usd_idr_rate: float,
    ) -> TradeRecord:
        total_fees = pos.realized_fees_usd + max(0.0, pos.funding_fees_usd)
        net_pnl_usd = pos.realized_gross_usd - pos.realized_fees_usd - pos.funding_fees_usd
        risk_usd = max(pos.initial_risk_dist * pos.initial_units, 1e-6)
        r_mult = net_pnl_usd / risk_usd
        return TradeRecord(
            trade_id=pos.trade_id,
            entry_time=pos.entry_time,
            exit_time=exit_time,
            side=pos.side,
            regime=pos.regime.value,  # type: ignore[arg-type]
            entry_price=pos.entry_price,
            exit_price=pos.last_exit_price or pos.entry_price,
            sl_price=pos.initial_sl,
            bep_price=pos.bep_price if pos.bep_triggered else None,
            tp1_price=pos.tp1_price,
            tp2_price=pos.tp2_price,
            bep_triggered=pos.bep_triggered,
            tp1_hit=pos.tp1_hit,
            tp2_hit=pos.tp2_hit,
            exit_reason=pos.exit_reason,
            units=round(pos.initial_units, 5),
            gross_pnl_usd=round(pos.realized_gross_usd, 2),
            fees_usd=round(total_fees, 2),
            net_pnl_usd=round(net_pnl_usd, 2),
            net_pnl_idr=round(net_pnl_usd * usd_idr_rate, 2),
            r_multiple=round(r_mult, 3),
            equity_after_usd=round(equity_after_usd, 2),
            equity_after_idr=round(equity_after_usd * usd_idr_rate, 2),
        )

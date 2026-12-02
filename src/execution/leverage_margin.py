"""Forex & Crypto Leverage, Margin & Stop-Out Protection Engine (`src/execution/leverage_margin.py`).

Implements PRD v6 Section 2:
- Spread-adjusted position sizing (`d_eff = |entry - sl| + spread_est`)
- XAU/USD `STANDARD_100OZ` (min 0.01 lot = 1 oz) vs `CENT_MICRO_1OZ` (min 0.01 micro-contract = 0.01 oz)
- BTC/USDT fractional sizing (`0.0001 BTC` step)
- Required margin, Free Margin % (`>= 70%`), Effective Leverage cap (`<= 10x` XAU, `<= 5x` BTC)
- Liquidation / Stop-Out Distance Rule (`>= 3.5 * d_SL`)
"""

from __future__ import annotations

import math

from src.core.schemas import AssetSymbol, LeverageAccountConfig, LeverageSizingResult


def _floor_step(value: float, step: float) -> float:
    if step <= 0.0 or value <= 0.0:
        return 0.0
    return math.floor(value / step) * step


class LeverageMarginEngine:
    """Anti-liquidation Forex & Crypto Leverage/Margin Calculator."""

    def __init__(self, config: LeverageAccountConfig | None = None) -> None:
        self.config = config or LeverageAccountConfig()

    def equity_to_usd(self, balance: float | None = None) -> float:
        bal = self.config.initial_balance if balance is None else balance
        return float(bal) if self.config.currency == "USD" else float(bal) / float(self.config.usd_idr_rate)

    def calculate_order_sizing(
        self,
        asset: AssetSymbol,
        entry_price: float,
        stop_loss: float,
        current_equity_usd: float | None = None,
        spread_est_price: float = 0.0,
        meta_multiplier: float = 1.0,
        existing_margin_used_usd: float = 0.0,
        stop_out_margin_level_pct: float = 50.0,
    ) -> LeverageSizingResult:
        """Compute spread-adjusted lot size with hard margin, leverage & liquidation safety gates."""
        eq_usd = self.equity_to_usd() if current_equity_usd is None else float(current_equity_usd)
        d_sl = abs(float(entry_price) - float(stop_loss))
        d_eff = d_sl + max(0.0, float(spread_est_price))

        if eq_usd <= 0.0 or entry_price <= 0.0 or d_eff <= 1e-8:
            return LeverageSizingResult(
                allowed=False,
                status="MARGIN_BLOCKED",
                warning="Invalid equity, entry price, or stop-loss distance.",
                equity_usd=round(eq_usd, 2),
                risk_usd=0.0,
                actual_risk_pct=0.0,
                units=0.0,
                lots=0.0,
                notional_usd=0.0,
                required_margin_usd=0.0,
                free_margin_pct=100.0,
                effective_leverage=0.0,
                liquidation_distance_multiple=0.0,
            )

        risk_budget_usd = eq_usd * (self.config.risk_per_trade_pct / 100.0) * max(0.25, min(1.25, meta_multiplier))

        if asset == AssetSymbol.XAUUSD:
            acct_lev = float(self.config.xau_account_leverage)
            max_eff_lev = float(self.config.max_effective_leverage_xau)
            if self.config.xau_account_type == "STANDARD_100OZ":
                contract_size = 100.0
                lot_step = 0.01
                min_lot = 0.01
            else:
                # CENT / MICRO account: 1 contract = 1 oz, min_lot = 0.01 (0.01 oz = 0.0001 std lot)
                contract_size = 1.0
                lot_step = 0.01
                min_lot = 0.01

            raw_lots = risk_budget_usd / (d_eff * contract_size)
            lots = round(_floor_step(raw_lots, lot_step), 4)
            if lots < min_lot:
                min_risk_pct = (min_lot * contract_size * d_eff / eq_usd) * 100.0
                return LeverageSizingResult(
                    allowed=False,
                    status="MIN_LOT_EXCEEDS_RISK",
                    warning=(
                        f"Minimum {min_lot} lot ({min_lot * contract_size:.2f} oz) risks {min_risk_pct:.2f}% "
                        f"> budget {self.config.risk_per_trade_pct:.2f}%. Switch to CENT_MICRO_1OZ."
                    ),
                    equity_usd=round(eq_usd, 2),
                    risk_usd=round(risk_budget_usd, 2),
                    actual_risk_pct=round(min_risk_pct, 2),
                    units=0.0,
                    lots=0.0,
                    notional_usd=0.0,
                    required_margin_usd=0.0,
                    free_margin_pct=100.0,
                    effective_leverage=0.0,
                    liquidation_distance_multiple=0.0,
                )

            # Enforce Effective Leverage Cap (<= 10x XAU)
            max_notional = eq_usd * max_eff_lev
            max_lots_lev = _floor_step(max_notional / (entry_price * contract_size), lot_step)
            lots = round(min(lots, max_lots_lev), 4)
            units = round(lots * contract_size, 4)
        else:
            acct_lev = float(self.config.btc_account_leverage)
            max_eff_lev = float(self.config.max_effective_leverage_btc)
            step = 0.0001
            raw_units = risk_budget_usd / d_eff
            max_units_lev = (eq_usd * max_eff_lev) / entry_price
            units = round(_floor_step(min(raw_units, max_units_lev), step), 5)
            lots = units

        if units <= 0.0:
            return LeverageSizingResult(
                allowed=False,
                status="MARGIN_BLOCKED",
                warning="Units reduced to 0 by effective leverage cap.",
                equity_usd=round(eq_usd, 2),
                risk_usd=round(risk_budget_usd, 2),
                actual_risk_pct=0.0,
                units=0.0,
                lots=0.0,
                notional_usd=0.0,
                required_margin_usd=0.0,
                free_margin_pct=100.0,
                effective_leverage=0.0,
                liquidation_distance_multiple=0.0,
            )

        notional = units * entry_price
        req_margin = notional / acct_lev
        total_margin = existing_margin_used_usd + req_margin
        free_margin_pct = ((eq_usd - total_margin) / eq_usd) * 100.0
        eff_lev = notional / eq_usd
        actual_risk_usd = units * d_eff
        actual_risk_pct = (actual_risk_usd / eq_usd) * 100.0

        # Liquidation / Stop-Out distance calculation:
        # Stop-out occurs when Equity_remaining = stop_out_level * total_margin
        # Max price move before stop-out = (eq_usd - stop_out_frac * total_margin) / units
        stop_out_equity = (stop_out_margin_level_pct / 100.0) * total_margin
        liq_move_price = max(0.0, (eq_usd - stop_out_equity) / max(units, 1e-9))
        liq_mult = liq_move_price / max(d_sl, 1e-8)

        if free_margin_pct < self.config.min_free_margin_pct:
            return LeverageSizingResult(
                allowed=False,
                status="MARGIN_BLOCKED",
                warning=f"Free margin {free_margin_pct:.1f}% < min {self.config.min_free_margin_pct:.1f}%.",
                equity_usd=round(eq_usd, 2),
                risk_usd=round(actual_risk_usd, 2),
                actual_risk_pct=round(actual_risk_pct, 3),
                units=0.0,
                lots=0.0,
                notional_usd=round(notional, 2),
                required_margin_usd=round(req_margin, 2),
                free_margin_pct=round(free_margin_pct, 2),
                effective_leverage=round(eff_lev, 2),
                liquidation_distance_multiple=round(liq_mult, 2),
            )

        if liq_mult < 3.5:
            return LeverageSizingResult(
                allowed=False,
                status="LIQUIDATION_TOO_CLOSE",
                warning=f"Liquidation distance {liq_mult:.2f}x SL < required 3.5x SL.",
                equity_usd=round(eq_usd, 2),
                risk_usd=round(actual_risk_usd, 2),
                actual_risk_pct=round(actual_risk_pct, 3),
                units=0.0,
                lots=0.0,
                notional_usd=round(notional, 2),
                required_margin_usd=round(req_margin, 2),
                free_margin_pct=round(free_margin_pct, 2),
                effective_leverage=round(eff_lev, 2),
                liquidation_distance_multiple=round(liq_mult, 2),
            )

        return LeverageSizingResult(
            allowed=True,
            status="OK",
            warning=None,
            equity_usd=round(eq_usd, 2),
            risk_usd=round(actual_risk_usd, 2),
            actual_risk_pct=round(actual_risk_pct, 3),
            units=units,
            lots=lots,
            notional_usd=round(notional, 2),
            required_margin_usd=round(req_margin, 2),
            free_margin_pct=round(free_margin_pct, 2),
            effective_leverage=round(eff_lev, 2),
            liquidation_distance_multiple=round(liq_mult, 2),
        )

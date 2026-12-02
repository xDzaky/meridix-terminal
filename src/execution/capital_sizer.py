"""Multi-Currency Capital Sizer & Risk Guard (`src/execution/capital_sizer.py`).

Implements PRD v3 Section 4:
- IDR <-> USD conversion (`E_USD = E_input / usd_idr_rate` for IDR)
- Fixed-fractional position sizing (`RiskUSD = E_USD * r`, `Units = RiskUSD / |entry - sl|`)
- Asset-specific Minimum Lot Guard:
  - XAU/USD: 0.01 Micro Lot = 1 oz. Blocks with `CAPITAL_GUARD_WARNING` if 1 oz risk
    exceeds 2.0% of equity (unless `allow_micro_lot_override=True` for cent/nano accounts).
  - BTC/USDT: Fractional down to 0.0001 BTC so Rp10M ($625) trades exact 0.5%-1.0% risk.
- Dynamic compounding + Drawdown De-Risking (> 5% DD from peak cuts risk to 0.5x until ATH).
- Daily loss limit (`max_daily_loss_pct`) and `max_trades_per_day` hard enforcement.
"""

from __future__ import annotations

from datetime import UTC, datetime

from src.core.schemas import AssetSymbol, CapitalConfig, CapitalSizingResult


class CapitalSizer:
    """Stateful capital compounding, drawdown throttle, and lot-floor guard."""

    def __init__(self, config: CapitalConfig | None = None) -> None:
        self.config = config or CapitalConfig()
        self.initial_equity_usd = self.to_usd(self.config.initial_balance)
        self.current_equity_usd = self.initial_equity_usd
        self.peak_equity_usd = self.initial_equity_usd
        self._current_day: str | None = None
        self._day_start_equity_usd: float = self.initial_equity_usd
        self._trades_today: int = 0
        self.blocked_by_capital_guard: int = 0

    def to_usd(self, amount: float) -> float:
        if self.config.currency == "USD":
            return float(amount)
        return float(amount) / float(self.config.usd_idr_rate)

    def to_idr(self, amount_usd: float) -> float:
        return float(amount_usd) * float(self.config.usd_idr_rate)

    @property
    def current_equity_idr(self) -> float:
        return self.to_idr(self.current_equity_usd)

    @property
    def current_drawdown_pct(self) -> float:
        if self.peak_equity_usd <= 0.0:
            return 0.0
        return max(0.0, (self.peak_equity_usd - self.current_equity_usd) / self.peak_equity_usd * 100.0)

    @property
    def is_drawdown_throttled(self) -> bool:
        return self.current_drawdown_pct > 5.0

    def _roll_day_if_needed(self, timestamp_utc: datetime) -> None:
        ts = timestamp_utc if timestamp_utc.tzinfo is not None else timestamp_utc.replace(tzinfo=UTC)
        day_key = ts.strftime("%Y-%m-%d")
        if self._current_day != day_key:
            self._current_day = day_key
            self._day_start_equity_usd = self.current_equity_usd
            self._trades_today = 0

    def daily_loss_pct(self, timestamp_utc: datetime) -> float:
        self._roll_day_if_needed(timestamp_utc)
        if self._day_start_equity_usd <= 0.0:
            return 0.0
        loss = self._day_start_equity_usd - self.current_equity_usd
        return max(0.0, (loss / self._day_start_equity_usd) * 100.0)

    def record_trade_opened(self, timestamp_utc: datetime) -> None:
        self._roll_day_if_needed(timestamp_utc)
        self._trades_today += 1

    def record_trade_closed(self, net_pnl_usd: float, timestamp_utc: datetime) -> None:
        self._roll_day_if_needed(timestamp_utc)
        self.current_equity_usd = max(1.0, self.current_equity_usd + float(net_pnl_usd))
        if self.current_equity_usd > self.peak_equity_usd:
            self.peak_equity_usd = self.current_equity_usd

    def size_position(
        self,
        asset: AssetSymbol,
        entry_price: float,
        stop_loss: float,
        timestamp_utc: datetime | None = None,
        regime_risk_multiplier: float = 1.0,
    ) -> CapitalSizingResult:
        """Compute compliant position size enforcing daily limits, DD throttle, and lot floor."""
        now = timestamp_utc or datetime.now(UTC)
        self._roll_day_if_needed(now)

        eq_usd = self.current_equity_usd
        eq_idr = self.to_idr(eq_usd)

        # 1. Hard Daily Loss Limit Guard
        d_loss = self.daily_loss_pct(now)
        if d_loss >= self.config.max_daily_loss_pct:
            return CapitalSizingResult(
                allowed=False,
                status="DAILY_LOSS_BLOCKED",
                warning=f"Daily loss {d_loss:.2f}% reached max_daily_loss_pct ({self.config.max_daily_loss_pct:.2f}%).",
                equity_usd=round(eq_usd, 2),
                equity_idr=round(eq_idr, 2),
                effective_risk_pct=0.0,
                drawdown_throttle_active=self.is_drawdown_throttled,
                risk_usd=0.0,
                units=0.0,
                lots=0.0,
                min_lot_risk_pct=0.0,
            )

        # 2. Hard Max Trades Per Day Guard
        if self._trades_today >= self.config.max_trades_per_day:
            return CapitalSizingResult(
                allowed=False,
                status="MAX_TRADES_BLOCKED",
                warning=f"Reached max_trades_per_day ({self.config.max_trades_per_day}).",
                equity_usd=round(eq_usd, 2),
                equity_idr=round(eq_idr, 2),
                effective_risk_pct=0.0,
                drawdown_throttle_active=self.is_drawdown_throttled,
                risk_usd=0.0,
                units=0.0,
                lots=0.0,
                min_lot_risk_pct=0.0,
            )

        sl_dist = abs(float(entry_price) - float(stop_loss))
        if sl_dist <= 1e-8 or entry_price <= 0.0:
            return CapitalSizingResult(
                allowed=False,
                status="CAPITAL_GUARD_WARNING",
                warning="Invalid stop-loss distance (<= 0).",
                equity_usd=round(eq_usd, 2),
                equity_idr=round(eq_idr, 2),
                effective_risk_pct=0.0,
                drawdown_throttle_active=self.is_drawdown_throttled,
                risk_usd=0.0,
                units=0.0,
                lots=0.0,
                min_lot_risk_pct=0.0,
            )

        # 3. Drawdown De-Risking (> 5% DD halves risk until new ATH)
        dd_throttle = self.is_drawdown_throttled
        eff_risk_pct = float(self.config.risk_per_trade_pct) * max(0.25, min(1.0, regime_risk_multiplier))
        if dd_throttle:
            eff_risk_pct *= 0.5

        # Never risk more than remaining daily loss budget
        remaining_daily_pct = max(0.0, self.config.max_daily_loss_pct - d_loss)
        eff_risk_pct = min(eff_risk_pct, remaining_daily_pct)

        risk_usd = eq_usd * (eff_risk_pct / 100.0)
        raw_units = risk_usd / sl_dist
        max_units_lev = (eq_usd * self.config.max_leverage) / entry_price
        units = min(raw_units, max_units_lev)

        # 4. Asset-Specific Minimum Lot Floor Guard
        if asset == AssetSymbol.XAUUSD:
            min_micro_oz = 1.0  # 0.01 Standard Lot = 1 oz
            min_lot_risk_usd = min_micro_oz * sl_dist
            min_lot_risk_pct = (min_lot_risk_usd / eq_usd) * 100.0

            if units < min_micro_oz:
                max_allowed_micro_risk = max(2.0, self.config.risk_per_trade_pct)
                use_nano = self.config.allow_micro_lot_override or self.config.account_type == "CENT_NANO"
                if not use_nano:
                    if min_lot_risk_pct > max_allowed_micro_risk:
                        self.blocked_by_capital_guard += 1
                        return CapitalSizingResult(
                            allowed=False,
                            status="CAPITAL_GUARD_WARNING",
                            warning=(
                                f"0.01 lot XAU (1 oz) SL=${sl_dist:.2f} risks {min_lot_risk_pct:.2f}% "
                                f"of ${eq_usd:.2f} equity (limit {max_allowed_micro_risk:.1f}%). "
                                "Use cent/nano account (0.001 lot) or tighter timeframe."
                            ),
                            equity_usd=round(eq_usd, 2),
                            equity_idr=round(eq_idr, 2),
                            effective_risk_pct=round(eff_risk_pct, 4),
                            drawdown_throttle_active=dd_throttle,
                            risk_usd=round(risk_usd, 2),
                            units=0.0,
                            lots=0.0,
                            min_lot_risk_pct=round(min_lot_risk_pct, 2),
                        )
                    # Within <= 2% guard: use 1.0 oz (0.01 micro lot) if within leverage
                    if min_micro_oz <= max_units_lev:
                        units = min_micro_oz
                        eff_risk_pct = min_lot_risk_pct
                        risk_usd = min_lot_risk_usd
                    else:
                        self.blocked_by_capital_guard += 1
                        return CapitalSizingResult(
                            allowed=False,
                            status="CAPITAL_GUARD_WARNING",
                            warning="Insufficient margin/leverage for 0.01 lot XAU (1 oz).",
                            equity_usd=round(eq_usd, 2),
                            equity_idr=round(eq_idr, 2),
                            effective_risk_pct=round(eff_risk_pct, 4),
                            drawdown_throttle_active=dd_throttle,
                            risk_usd=round(risk_usd, 2),
                            units=0.0,
                            lots=0.0,
                            min_lot_risk_pct=round(min_lot_risk_pct, 2),
                        )
                else:
                    # Nano/cent lot precision (0.01 oz = 0.0001 standard lot)
                    units = max(0.01, round(units, 4))
            else:
                units = round(units, 2)

            lots = round(units / 100.0, 4)
        else:
            # BTC/USDT supports fractional down to 0.0001 BTC
            min_btc = 0.0001
            min_lot_risk_pct = (min_btc * sl_dist / eq_usd) * 100.0
            units = max(min_btc, round(units, 5))
            if units * sl_dist > risk_usd * 1.05:
                units = round(risk_usd / sl_dist, 6)
            lots = units

        if units <= 0.0:
            self.blocked_by_capital_guard += 1
            return CapitalSizingResult(
                allowed=False,
                status="CAPITAL_GUARD_WARNING",
                warning="Computed units <= 0.",
                equity_usd=round(eq_usd, 2),
                equity_idr=round(eq_idr, 2),
                effective_risk_pct=round(eff_risk_pct, 4),
                drawdown_throttle_active=dd_throttle,
                risk_usd=round(risk_usd, 2),
                units=0.0,
                lots=0.0,
                min_lot_risk_pct=round(min_lot_risk_pct, 2),
            )

        return CapitalSizingResult(
            allowed=True,
            status="OK",
            warning=None,
            equity_usd=round(eq_usd, 2),
            equity_idr=round(eq_idr, 2),
            effective_risk_pct=round(eff_risk_pct, 4),
            drawdown_throttle_active=dd_throttle,
            risk_usd=round(units * sl_dist, 2),
            units=units,
            lots=lots,
            min_lot_risk_pct=round(min_lot_risk_pct, 2),
        )

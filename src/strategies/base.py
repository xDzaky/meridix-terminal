"""Single Strategy Kernel Interface (`src/strategies/base.py`).

Shared 100% by Backtest, Paper/Demo, and 24/7 Live Trading Daemon (Zero Code Divergence).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal, Protocol

from src.core.schemas import AssetSymbol, OHLCVBar


@dataclass(frozen=True)
class StrategySignal:
    """Canonical decision emitted by a strategy kernel on a closed bar."""

    timestamp_utc: datetime
    asset: AssetSymbol
    action: Literal["LONG", "SHORT", "FLAT"]
    setup_name: str  # e.g. "XAU_SWEEP", "XAU_PULLBACK", "BTC_TREND_V2", "NONE"
    score: float  # -100 .. +100
    regime: str
    entry_price: float
    stop_loss: float
    tp1_price: float
    tp2_price: float
    tp1_pct: float
    tp2_pct: float
    runner_pct: float
    atr_14: float
    risk_multiplier: float = 1.0
    trailing_mode: Literal["SUPERTREND", "CHANDELIER"] = "SUPERTREND"
    trailing_level: float | None = None
    force_flatten_utc_hour: int | None = None
    blocked_reason: str | None = None
    features_snapshot: dict[str, Any] = field(default_factory=dict)


class BaseStrategy(Protocol):
    asset: AssetSymbol
    warmup_bars: int

    def on_bar_close(self, bars: list[OHLCVBar], macro_score: float = 0.0) -> StrategySignal: ...

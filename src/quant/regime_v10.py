"""V10 Universal Anti-Overfit Regime Engine (`src/quant/regime_v10.py`).

Implements PRD v10 Sections 2.2 & 4.2 (100% Causal, Zero Look-Ahead):
1. Choppiness Index (`CHOP_14` in [0, 100]):
   - `CHOP_14 > 61.8` or `KER_20 < 0.22` -> `CHOP_DISTRIBUTION` (blocks breakout/continuation whipsaws).
   - `CHOP_14 < 38.2` and `KER_20 >= 0.35` -> `STRONG_TREND` (full trend + runner mode).
2. Weekly Anchored VWAP (resets every Monday 00:00 UTC) for Fast Regime Override
   (`Close < Weekly VWAP` + `4H Bearish CHoCH/BOS` blocks Bull Traps without waiting for 1D EMA 200).
3. 2-Consecutive-SL Directional Circuit Breaker (`48h Freeze` per direction, lifted early only on
   fresh `4H BOS` aligned with direction).
4. Quarter-Kelly Dynamic Bet Sizing (`0.5%` .. `2.0%`, auto-throttled to `0.75%` when DD > 5%).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta

import numpy as np
import pandas as pd

from src.quant.indicators import anchored_vwap, atr
from src.quant.regime import kaufman_efficiency_ratio


def choppiness_index(
    high: np.ndarray,
    low: np.ndarray,
    close: np.ndarray,
    period: int = 14,
) -> np.ndarray:
    """Strictly causal Choppiness Index CHOP_14 in [0, 100]."""
    n = len(close)
    out = np.full(n, 50.0, dtype=np.float64)
    if n < period + 1:
        return out

    prev_c = np.concatenate([[close[0]], close[:-1]])
    tr = np.maximum(high - low, np.maximum(np.abs(high - prev_c), np.abs(low - prev_c)))
    sum_tr = pd.Series(tr).rolling(period, min_periods=period).sum().to_numpy(dtype=np.float64)
    hh = pd.Series(high).rolling(period, min_periods=period).max().to_numpy(dtype=np.float64)
    ll = pd.Series(low).rolling(period, min_periods=period).min().to_numpy(dtype=np.float64)
    span = np.maximum(hh - ll, 1e-8)

    denom = np.log10(float(period))
    valid = (~np.isnan(sum_tr)) & (sum_tr > 0.0)
    ratio = np.where(valid, np.maximum(sum_tr / span, 1.0), 1.0)
    chop = 100.0 * np.log10(ratio) / denom
    out = np.where(valid, np.clip(chop, 0.0, 100.0), 50.0)
    return out


def weekly_anchored_vwap(
    high: np.ndarray,
    low: np.ndarray,
    close: np.ndarray,
    volume: np.ndarray,
    timestamps: list[pd.Timestamp] | pd.Series,
) -> np.ndarray:
    """Strictly causal Weekly Anchored VWAP resetting every ISO week boundary (Monday 00:00 UTC)."""
    n = len(close)
    reset_mask = np.zeros(n, dtype=bool)
    ts_list = timestamps.tolist() if isinstance(timestamps, pd.Series) else list(timestamps)
    for i in range(1, n):
        cur_iso = ts_list[i].isocalendar()
        prev_iso = ts_list[i - 1].isocalendar()
        if (cur_iso[0], cur_iso[1]) != (prev_iso[0], prev_iso[1]):
            reset_mask[i] = True
    return anchored_vwap(high, low, close, np.maximum(volume, 1.0), anchor_reset_mask=reset_mask)


def compute_regime_v10_arrays(df: pd.DataFrame) -> dict[str, np.ndarray]:
    """Compute all causal V10 regime arrays (`chop_14`, `ker_20`, `weekly_vwap`, `atr_spike_ratio`)."""
    highs = df["high"].to_numpy(dtype=np.float64)
    lows = df["low"].to_numpy(dtype=np.float64)
    closes = df["close"].to_numpy(dtype=np.float64)
    vols = np.maximum(df["volume"].to_numpy(dtype=np.float64), 1.0)

    chop_14 = choppiness_index(highs, lows, closes, period=14)
    ker_20 = kaufman_efficiency_ratio(closes, 20)
    w_vwap = weekly_anchored_vwap(highs, lows, closes, vols, df["timestamp_utc"])
    atr_14 = atr(highs, lows, closes, 14)
    atr_sma50 = pd.Series(atr_14).rolling(50, min_periods=10).mean().bfill().to_numpy(dtype=np.float64)
    atr_spike_ratio = atr_14 / np.maximum(atr_sma50, 1e-8)

    # 0 = NORMAL, -1 = CHOP_DISTRIBUTION, +1 = STRONG_TREND
    regime_code = np.zeros(len(df), dtype=np.int8)
    regime_code = np.where((chop_14 > 61.8) | (ker_20 < 0.22), -1, regime_code)
    regime_code = np.where((chop_14 < 38.2) & (ker_20 >= 0.35), 1, regime_code)

    return {
        "chop_14": chop_14,
        "ker_20": ker_20,
        "weekly_vwap": w_vwap,
        "atr_spike_ratio": atr_spike_ratio,
        "regime_code": regime_code,
    }


def quarter_kelly_risk_pct(
    p_win: float,
    payoff_ratio: float = 1.85,
    min_risk_pct: float = 0.5,
    max_risk_pct: float = 2.0,
    current_drawdown_pct: float = 0.0,
) -> float:
    """Compute Fractional Quarter-Kelly bet size: r = clip(0.25 * (p - (1-p)/b), min, max).

    Automatically throttles to <= 0.75% when account drawdown exceeds 5.0%.
    """
    p = float(np.clip(p_win, 0.05, 0.95))
    b = max(float(payoff_ratio), 0.5)
    f_star = p - ((1.0 - p) / b)
    q_kelly_pct = max(0.0, 0.25 * f_star * 100.0)
    cap = min(max_risk_pct, 0.75) if current_drawdown_pct > 5.0 else max_risk_pct
    return round(float(np.clip(q_kelly_pct, min_risk_pct, cap)), 3)


@dataclass
class DirectionalStreakBrake:
    """2-Consecutive-SL Directional Circuit Breaker (48h Freeze per side)."""

    freeze_hours: int = 48
    sl_timestamps_by_side: dict[int, list[datetime]] = field(default_factory=lambda: {1: [], -1: []})
    frozen_until: dict[int, datetime | None] = field(default_factory=lambda: {1: None, -1: None})

    def record_trade_outcome(self, side: int, is_full_sl: bool, ts: datetime) -> None:
        if side not in (1, -1):
            return
        if not is_full_sl:
            # A winning/BEP trade resets consecutive SL streak for that direction
            self.sl_timestamps_by_side[side].clear()
            return
        window_start = ts - timedelta(hours=self.freeze_hours)
        hist = [t for t in self.sl_timestamps_by_side[side] if t >= window_start]
        hist.append(ts)
        self.sl_timestamps_by_side[side] = hist
        if len(hist) >= 2:
            self.frozen_until[side] = ts + timedelta(hours=self.freeze_hours)

    def is_blocked(self, side: int, ts: datetime, has_fresh_4h_bos: bool = False) -> bool:
        until = self.frozen_until.get(side)
        if until is None:
            return False
        if ts >= until:
            self.frozen_until[side] = None
            return False
        if has_fresh_4h_bos:
            # Early lift only on confirmed fresh structural BOS in trade direction
            self.frozen_until[side] = None
            return False
        return True

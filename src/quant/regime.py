"""Quantitative Regime & Volatility Indicators (`src/quant/regime.py`).

Implements PRD v4 Section 3:
- Kaufman Efficiency Ratio (`KER_20`) for BTC chop vs clean trend detection
- Chandelier Exit (`CE_long`, `CE_short`, period=22, mult=3.0) for fat-tail runner trailing
- Realized Volatility Targeting (`w_vol = clip(0.025 / sigma_realized_14d, 0.5, 1.25)`)
"""

from __future__ import annotations

import numpy as np

from src.quant.indicators import atr


def kaufman_efficiency_ratio(closes: np.ndarray, period: int = 20) -> np.ndarray:
    """Compute causal Kaufman Efficiency Ratio `KER_period(t) in [0, 1]`."""
    n = len(closes)
    out = np.full(n, 0.25, dtype=np.float64)
    if n <= period:
        return out
    abs_diff = np.abs(np.diff(closes, prepend=closes[0]))
    csum = np.cumsum(np.insert(abs_diff, 0, 0.0))
    for i in range(period, n):
        direction = abs(closes[i] - closes[i - period])
        volatility = csum[i + 1] - csum[i - period + 1]
        out[i] = float(np.clip(direction / volatility, 0.0, 1.0)) if volatility > 1e-12 else 0.0
    return out


def classify_ker_regime(ker_val: float) -> str:
    """Classify BTC regime per PRD v4 Section 3.1."""
    if ker_val >= 0.35:
        return "CLEAN_TREND"
    if ker_val >= 0.20:
        return "TRANSITIONAL"
    return "CHOP"


def chandelier_exit(
    highs: np.ndarray,
    lows: np.ndarray,
    closes: np.ndarray,
    period: int = 22,
    multiplier: float = 3.0,
) -> tuple[np.ndarray, np.ndarray]:
    """Compute causal Chandelier Exit `(ce_long, ce_short)` arrays."""
    n = len(closes)
    atr_p = atr(highs, lows, closes, period)
    ce_long = np.empty(n, dtype=np.float64)
    ce_short = np.empty(n, dtype=np.float64)
    for i in range(n):
        start = max(0, i - period + 1)
        hh = float(np.max(highs[start : i + 1]))
        ll = float(np.min(lows[start : i + 1]))
        ce_long[i] = hh - multiplier * atr_p[i]
        ce_short[i] = ll + multiplier * atr_p[i]
    return ce_long, ce_short


def volatility_target_multiplier(
    closes: np.ndarray,
    bars_per_day: int = 24,
    lookback_days: int = 14,
    target_daily_vol: float = 0.025,
    min_mult: float = 0.50,
    max_mult: float = 1.25,
) -> np.ndarray:
    """Compute causal `w_vol = clip(target_daily_vol / sigma_realized_14d, 0.5, 1.25)`."""
    n = len(closes)
    out = np.ones(n, dtype=np.float64)
    win = max(12, lookback_days * bars_per_day)
    if n < 10:
        return out
    log_r = np.zeros(n, dtype=np.float64)
    log_r[1:] = np.log(np.maximum(closes[1:], 1e-6) / np.maximum(closes[:-1], 1e-6))
    scale = np.sqrt(float(bars_per_day))
    for i in range(10, n):
        start = max(1, i - win + 1)
        sigma_bar = float(np.std(log_r[start : i + 1], ddof=1)) if (i - start) >= 2 else 0.0
        sigma_daily = sigma_bar * scale
        if sigma_daily > 1e-6:
            out[i] = float(np.clip(target_daily_vol / sigma_daily, min_mult, max_mult))
    return out

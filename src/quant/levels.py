"""Levels & Regime Toolkit (`src/quant/levels.py`): Classic Pivots, Fibonacci, Donchian, ADX regime, Ichimoku.

All values are strictly causal (use only bars up to and including the current closed bar).
- ADX(14) regime filter dampens trend-following composite scores in RANGING markets (whipsaw protection).
- levels_score in [-1, +1] blends pivot position, Donchian breakout, and (BTC only) Ichimoku cloud state.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from src.core.schemas import AssetSymbol, OHLCVBar
from src.quant.indicators import atr


@dataclass(frozen=True)
class LevelsContext:
    adx: float
    regime: str  # TRENDING | TRANSITION | RANGING
    regime_factor: float
    levels_score: float
    key_levels: dict[str, float] = field(default_factory=dict)
    ichimoku_state: str | None = None


def adx(high: np.ndarray, low: np.ndarray, close: np.ndarray, period: int = 14) -> np.ndarray:
    """Wilder ADX. Returns array aligned to input (NaN until 2*period bars)."""
    h = np.asarray(high, dtype=np.float64)
    lo = np.asarray(low, dtype=np.float64)
    c = np.asarray(close, dtype=np.float64)
    n = len(c)
    out = np.full(n, np.nan, dtype=np.float64)
    if n < 2 * period + 1:
        return out

    up = h[1:] - h[:-1]
    down = lo[:-1] - lo[1:]
    plus_dm = np.where((up > down) & (up > 0.0), up, 0.0)
    minus_dm = np.where((down > up) & (down > 0.0), down, 0.0)
    tr = np.maximum(h[1:] - lo[1:], np.maximum(np.abs(h[1:] - c[:-1]), np.abs(lo[1:] - c[:-1])))

    def wilder(arr: np.ndarray) -> np.ndarray:
        res = np.full(len(arr), np.nan)
        res[period - 1] = float(np.sum(arr[:period]))
        for i in range(period, len(arr)):
            res[i] = res[i - 1] - res[i - 1] / period + arr[i]
        return res

    tr_s = wilder(tr)
    pdm_s = wilder(plus_dm)
    mdm_s = wilder(minus_dm)
    with np.errstate(divide="ignore", invalid="ignore"):
        pdi = 100.0 * pdm_s / tr_s
        mdi = 100.0 * mdm_s / tr_s
        dx = 100.0 * np.abs(pdi - mdi) / (pdi + mdi)
    dx = np.nan_to_num(dx, nan=0.0)

    adx_v = np.full(len(dx), np.nan)
    start = 2 * period - 2
    adx_v[start] = float(np.mean(dx[period - 1 : start + 1]))
    for i in range(start + 1, len(dx)):
        adx_v[i] = (adx_v[i - 1] * (period - 1) + dx[i]) / period
    out[1:] = adx_v
    return out


def classic_pivots(prev_high: float, prev_low: float, prev_close: float) -> dict[str, float]:
    p = (prev_high + prev_low + prev_close) / 3.0
    rng = prev_high - prev_low
    return {
        "pivot": p,
        "r1": 2.0 * p - prev_low,
        "s1": 2.0 * p - prev_high,
        "r2": p + rng,
        "s2": p - rng,
    }


def fibonacci_levels(high: np.ndarray, low: np.ndarray, window: int = 96) -> dict[str, float]:
    h = np.asarray(high[-window:], dtype=np.float64)
    lo = np.asarray(low[-window:], dtype=np.float64)
    hi_idx, lo_idx = int(np.argmax(h)), int(np.argmin(lo))
    hi_px, lo_px = float(h[hi_idx]), float(lo[lo_idx])
    rng = hi_px - lo_px
    if rng <= 0.0:
        return {}
    up_swing = hi_idx > lo_idx  # most recent extreme is the high => retrace downward
    out: dict[str, float] = {}
    for ratio, key in ((0.382, "fib_382"), (0.5, "fib_500"), (0.618, "fib_618")):
        out[key] = hi_px - ratio * rng if up_swing else lo_px + ratio * rng
    return out


def donchian(high: np.ndarray, low: np.ndarray, period: int = 20) -> tuple[float, float]:
    """Channel from the PREVIOUS `period` bars (excludes the current bar -> usable breakout signal)."""
    h = np.asarray(high, dtype=np.float64)
    lo = np.asarray(low, dtype=np.float64)
    if len(h) < period + 1:
        return (float(np.max(h)), float(np.min(lo)))
    return (float(np.max(h[-period - 1 : -1])), float(np.min(lo[-period - 1 : -1])))


def ichimoku_state(high: np.ndarray, low: np.ndarray, close: np.ndarray) -> tuple[float, str]:
    """Returns (score in [-1, 1], state label). Cloud at bar t is built from data 26 bars earlier (causal)."""
    h = np.asarray(high, dtype=np.float64)
    lo = np.asarray(low, dtype=np.float64)
    c = np.asarray(close, dtype=np.float64)
    n = len(c)
    if n < 52 + 26:
        return (0.0, "INSUFFICIENT_HISTORY")

    def mid(end: int, period: int) -> float:
        return 0.5 * (float(np.max(h[end - period + 1 : end + 1])) + float(np.min(lo[end - period + 1 : end + 1])))

    tenkan = mid(n - 1, 9)
    kijun = mid(n - 1, 26)
    ref = n - 1 - 26
    span_a = 0.5 * (mid(ref, 9) + mid(ref, 26))
    span_b = mid(ref, 52)
    cloud_top, cloud_bot = max(span_a, span_b), min(span_a, span_b)
    px = float(c[-1])

    if px > cloud_top:
        base, label = 0.6, "ABOVE_CLOUD"
    elif px < cloud_bot:
        base, label = -0.6, "BELOW_CLOUD"
    else:
        base, label = 0.0, "INSIDE_CLOUD"
    tk = 0.4 if tenkan > kijun else (-0.4 if tenkan < kijun else 0.0)
    return (float(np.clip(base + tk, -1.0, 1.0)), label)


def compute_levels_context(
    asset: AssetSymbol, bars_exec: list[OHLCVBar], bars_1d: list[OHLCVBar]
) -> LevelsContext | None:
    if len(bars_exec) < 60:
        return None
    h = np.array([b.high for b in bars_exec], dtype=np.float64)
    lo = np.array([b.low for b in bars_exec], dtype=np.float64)
    c = np.array([b.close for b in bars_exec], dtype=np.float64)
    px = float(c[-1])

    atr_arr = atr(h, lo, c, 14)
    cur_atr = float(atr_arr[-1]) if not np.isnan(atr_arr[-1]) and atr_arr[-1] > 0 else px * 0.002

    adx_arr = adx(h, lo, c, 14)
    adx_val = float(adx_arr[-1]) if not np.isnan(adx_arr[-1]) else 20.0
    if adx_val < 18.0:
        regime, factor = "RANGING", 0.75
    elif adx_val < 25.0:
        regime, factor = "TRANSITION", 0.90
    else:
        regime, factor = "TRENDING", 1.0

    key_levels: dict[str, float] = {}
    s_pivot = 0.0
    if len(bars_1d) >= 2:
        last_exec_day = bars_exec[-1].timestamp_utc.date()
        ref_bar = bars_1d[-2] if bars_1d[-1].timestamp_utc.date() >= last_exec_day else bars_1d[-1]
        piv = classic_pivots(ref_bar.high, ref_bar.low, ref_bar.close)
        key_levels.update(piv)
        s_pivot = math.tanh((px - piv["pivot"]) / (1.5 * cur_atr))

    key_levels.update(fibonacci_levels(h, lo, window=min(96, len(h))))

    d_up, d_lo = donchian(h, lo, 20)
    key_levels["donchian_upper"] = d_up
    key_levels["donchian_lower"] = d_lo
    if px > d_up:
        s_donch = 1.0
    elif px < d_lo:
        s_donch = -1.0
    else:
        s_donch = 0.5 * (2.0 * (px - d_lo) / max(d_up - d_lo, 1e-9) - 1.0)

    ichi_label: str | None = None
    if asset == AssetSymbol.BTCUSDT:
        s_ichi, ichi_label = ichimoku_state(h, lo, c)
        score = 0.30 * s_pivot + 0.30 * s_donch + 0.40 * s_ichi
    else:
        score = 0.50 * s_pivot + 0.50 * s_donch

    return LevelsContext(
        adx=round(adx_val, 2),
        regime=regime,
        regime_factor=factor,
        levels_score=round(float(np.clip(score, -1.0, 1.0)), 4),
        key_levels={k: round(v, 2) for k, v in key_levels.items()},
        ichimoku_state=ichi_label,
    )

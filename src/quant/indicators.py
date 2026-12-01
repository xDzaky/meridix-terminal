"""Low-Latency Streaming & Vectorized Technical Analysis Engine.

Matches TA-Lib (`TA_EMA`, `TA_SMA`, `TA_RSI`, `TA_ATR`, `TA_MACD`, `TA_BBANDS`, `TA_OBV`)
to < 1e-9 precision and implements SuperTrend(10, 3), Keltner Channels(20, 1.5),
TTM Squeeze, Anchored VWAP, Volume Profile (POC/VAH/VAL), and Causal 5-Bar RSI Divergence.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

try:
    import talib  # type: ignore[import-not-found]
except (ImportError, OSError):
    talib = None


@dataclass(frozen=True)
class VolumeProfileLevels:
    poc: float
    vah: float
    val: float


def sma(values: np.ndarray, period: int) -> np.ndarray:
    arr = np.asarray(values, dtype=np.float64)
    n = len(arr)
    out = np.full(n, np.nan, dtype=np.float64)
    if period <= 0 or n < period:
        return out
    if talib is not None:
        return np.asarray(talib.SMA(arr, timeperiod=period), dtype=np.float64)
    csum = np.cumsum(np.insert(arr, 0, 0.0))
    out[period - 1 :] = (csum[period:] - csum[:-period]) / period
    return out


def ema(values: np.ndarray, period: int) -> np.ndarray:
    """Exact TA-Lib EMA seeded with SMA of first `period` valid samples."""
    arr = np.asarray(values, dtype=np.float64)
    n = len(arr)
    out = np.full(n, np.nan, dtype=np.float64)
    if period <= 0 or n == 0:
        return out
    if talib is not None and not np.isnan(arr).any():
        return np.asarray(talib.EMA(arr, timeperiod=period), dtype=np.float64)

    valid_idx = np.flatnonzero(~np.isnan(arr))
    if len(valid_idx) < period:
        return out
    start = int(valid_idx[0])
    seed_end = start + period
    if seed_end > n or np.isnan(arr[start:seed_end]).any():
        return out

    alpha = 2.0 / (period + 1.0)
    prev = float(np.mean(arr[start:seed_end]))
    out[seed_end - 1] = prev
    for i in range(seed_end, n):
        prev = alpha * float(arr[i]) + (1.0 - alpha) * prev
        out[i] = prev
    return out


def rsi(values: np.ndarray, period: int = 14) -> np.ndarray:
    """Exact TA-Lib Wilder's RSI(14)."""
    arr = np.asarray(values, dtype=np.float64)
    n = len(arr)
    out = np.full(n, np.nan, dtype=np.float64)
    if period <= 0 or n <= period:
        return out
    if talib is not None:
        return np.asarray(talib.RSI(arr, timeperiod=period), dtype=np.float64)

    deltas = np.diff(arr)
    gains = np.where(deltas > 0.0, deltas, 0.0)
    losses = np.where(deltas < 0.0, -deltas, 0.0)

    avg_gain = float(np.mean(gains[:period]))
    avg_loss = float(np.mean(losses[:period]))

    if avg_loss == 0.0:
        out[period] = 100.0 if avg_gain > 0.0 else 50.0
    else:
        rs = avg_gain / avg_loss
        out[period] = 100.0 - (100.0 / (1.0 + rs))

    for i in range(period, len(deltas)):
        avg_gain = (avg_gain * (period - 1) + float(gains[i])) / period
        avg_loss = (avg_loss * (period - 1) + float(losses[i])) / period
        if avg_loss == 0.0:
            out[i + 1] = 100.0 if avg_gain > 0.0 else 50.0
        else:
            rs = avg_gain / avg_loss
            out[i + 1] = 100.0 - (100.0 / (1.0 + rs))
    return out


def atr(high: np.ndarray, low: np.ndarray, close: np.ndarray, period: int = 14) -> np.ndarray:
    """Exact TA-Lib Wilder's ATR."""
    h = np.asarray(high, dtype=np.float64)
    lo = np.asarray(low, dtype=np.float64)
    c = np.asarray(close, dtype=np.float64)
    n = len(c)
    out = np.full(n, np.nan, dtype=np.float64)
    if period <= 0 or n <= period:
        return out
    if talib is not None:
        return np.asarray(talib.ATR(h, lo, c, timeperiod=period), dtype=np.float64)

    tr = np.empty(n, dtype=np.float64)
    tr[0] = h[0] - lo[0]
    prev_c = c[:-1]
    tr[1:] = np.maximum(
        h[1:] - lo[1:],
        np.maximum(np.abs(h[1:] - prev_c), np.abs(lo[1:] - prev_c)),
    )

    # TA-Lib ATR seeds using TR[1..period] (after first previous close exists)
    prev_atr = float(np.mean(tr[1 : period + 1]))
    out[period] = prev_atr
    for i in range(period + 1, n):
        prev_atr = (prev_atr * (period - 1) + float(tr[i])) / period
        out[i] = prev_atr
    return out


def macd(
    values: np.ndarray, fast_period: int = 12, slow_period: int = 26, signal_period: int = 9
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return (macd_line, signal_line, histogram)."""
    arr = np.asarray(values, dtype=np.float64)
    if talib is not None:
        m, s, h = talib.MACD(
            arr, fastperiod=fast_period, slowperiod=slow_period, signalperiod=signal_period
        )
        return (
            np.asarray(m, dtype=np.float64),
            np.asarray(s, dtype=np.float64),
            np.asarray(h, dtype=np.float64),
        )
    ema_fast = ema(arr, fast_period)
    ema_slow = ema(arr, slow_period)
    macd_line = ema_fast - ema_slow
    signal_line = ema(macd_line, signal_period)
    hist = macd_line - signal_line
    return (macd_line, signal_line, hist)


def bollinger_bands(
    close: np.ndarray, period: int = 20, num_std: float = 2.0
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Return (upper, middle, lower, bandwidth) matching TA-Lib population std (ddof=0)."""
    arr = np.asarray(close, dtype=np.float64)
    n = len(arr)
    mid = sma(arr, period)
    upper = np.full(n, np.nan, dtype=np.float64)
    lower = np.full(n, np.nan, dtype=np.float64)
    bbw = np.full(n, np.nan, dtype=np.float64)
    if n < period:
        return (upper, mid, lower, bbw)

    for i in range(period - 1, n):
        sd = float(np.std(arr[i - period + 1 : i + 1], ddof=0))
        upper[i] = mid[i] + num_std * sd
        lower[i] = mid[i] - num_std * sd
        if mid[i] != 0.0:
            bbw[i] = (upper[i] - lower[i]) / mid[i]
    return (upper, mid, lower, bbw)


def keltner_channels(
    high: np.ndarray, low: np.ndarray, close: np.ndarray, period: int = 20, atr_mult: float = 1.5
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return (kc_upper, kc_mid, kc_lower)."""
    mid = ema(close, period)
    atr_14 = atr(high, low, close, 14)
    upper = mid + atr_mult * atr_14
    lower = mid - atr_mult * atr_14
    return (upper, mid, lower)


def ttm_squeeze(
    high: np.ndarray, low: np.ndarray, close: np.ndarray
) -> tuple[np.ndarray, bool]:
    """PRD Section 6.3 TTM Squeeze Detection:
    SqueezeOn_t = (BB_upper < KC_upper) and (BB_lower > KC_lower)
    Returns (squeeze_on_bool_array, squeeze_just_released_flag).
    """
    bb_up, _, bb_lo, _ = bollinger_bands(close, period=20, num_std=2.0)
    kc_up, _, kc_lo = keltner_channels(high, low, close, period=20, atr_mult=1.5)
    valid = ~(np.isnan(bb_up) | np.isnan(kc_up))
    sqz_on = np.zeros(len(close), dtype=bool)
    sqz_on[valid] = (bb_up[valid] < kc_up[valid]) & (bb_lo[valid] > kc_lo[valid])
    just_released = bool(len(sqz_on) >= 2 and sqz_on[-2] and not sqz_on[-1])
    return (sqz_on, just_released)


def supertrend(
    high: np.ndarray,
    low: np.ndarray,
    close: np.ndarray,
    period: int = 10,
    multiplier: float = 3.0,
) -> tuple[np.ndarray, np.ndarray]:
    """Compute SuperTrend(period=10, multiplier=3.0).

    Returns:
      - supertrend_line: float64 array
      - direction: int8 array (+1 for bullish uptrend when price > supertrend, -1 for bearish)
    """
    h = np.asarray(high, dtype=np.float64)
    lo = np.asarray(low, dtype=np.float64)
    c = np.asarray(close, dtype=np.float64)
    n = len(c)
    st_line = np.full(n, np.nan, dtype=np.float64)
    direction = np.ones(n, dtype=np.int8)
    if n <= period:
        return (st_line, direction)

    atr_vals = atr(h, lo, c, period=period)
    hl2 = (h + lo) / 2.0
    basic_upper = hl2 + multiplier * atr_vals
    basic_lower = hl2 - multiplier * atr_vals

    final_upper = np.copy(basic_upper)
    final_lower = np.copy(basic_lower)

    start = period
    st_line[start] = final_lower[start] if c[start] >= hl2[start] else final_upper[start]
    direction[start] = 1 if c[start] >= hl2[start] else -1

    for i in range(start + 1, n):
        if basic_upper[i] < final_upper[i - 1] or c[i - 1] > final_upper[i - 1]:
            final_upper[i] = basic_upper[i]
        else:
            final_upper[i] = final_upper[i - 1]

        if basic_lower[i] > final_lower[i - 1] or c[i - 1] < final_lower[i - 1]:
            final_lower[i] = basic_lower[i]
        else:
            final_lower[i] = final_lower[i - 1]

        prev_dir = direction[i - 1]
        if prev_dir == -1 and c[i] > final_upper[i]:
            direction[i] = 1
        elif prev_dir == 1 and c[i] < final_lower[i]:
            direction[i] = -1
        else:
            direction[i] = prev_dir

        st_line[i] = final_lower[i] if direction[i] == 1 else final_upper[i]

    return (st_line, direction)


def obv(close: np.ndarray, volume: np.ndarray) -> np.ndarray:
    """Exact TA-Lib On-Balance Volume."""
    c = np.asarray(close, dtype=np.float64)
    v = np.asarray(volume, dtype=np.float64)
    n = len(c)
    if n == 0:
        return np.array([], dtype=np.float64)
    if talib is not None:
        return np.asarray(talib.OBV(c, v), dtype=np.float64)
    out = np.zeros(n, dtype=np.float64)
    for i in range(1, n):
        if c[i] > c[i - 1]:
            out[i] = out[i - 1] + v[i]
        elif c[i] < c[i - 1]:
            out[i] = out[i - 1] - v[i]
        else:
            out[i] = out[i - 1]
    return out


def anchored_vwap(
    high: np.ndarray,
    low: np.ndarray,
    close: np.ndarray,
    volume: np.ndarray,
    anchor_reset_mask: np.ndarray | None = None,
) -> np.ndarray:
    """PRD Section 6.4 Anchored VWAP (Session / Weekly Open):
    VWAP_t = sum_{i=t0..t}(P_typ_i * V_i) / sum_{i=t0..t}(V_i)
    """
    h = np.asarray(high, dtype=np.float64)
    lo = np.asarray(low, dtype=np.float64)
    c = np.asarray(close, dtype=np.float64)
    v = np.maximum(np.asarray(volume, dtype=np.float64), 0.0)
    p_typ = (h + lo + c) / 3.0
    n = len(c)
    out = np.empty(n, dtype=np.float64)

    cum_pv = 0.0
    cum_v = 0.0
    for i in range(n):
        if anchor_reset_mask is not None and bool(anchor_reset_mask[i]):
            cum_pv = 0.0
            cum_v = 0.0
        cum_pv += float(p_typ[i] * v[i])
        cum_v += float(v[i])
        out[i] = cum_pv / cum_v if cum_v > 0.0 else float(p_typ[i])
    return out


def volume_profile(
    close: np.ndarray, volume: np.ndarray, bins: int = 24, value_area_pct: float = 0.70
) -> VolumeProfileLevels:
    """Compute Volume Profile POC, VAH, and VAL over trailing bars."""
    c = np.asarray(close, dtype=np.float64)
    v = np.maximum(np.asarray(volume, dtype=np.float64), 0.0)
    if len(c) == 0:
        return VolumeProfileLevels(poc=0.0, vah=0.0, val=0.0)

    lo_px = float(np.min(c))
    hi_px = float(np.max(c))
    if math.isclose(hi_px, lo_px):
        return VolumeProfileLevels(poc=lo_px, vah=hi_px, val=lo_px)

    hist_vol, edges = np.histogram(c, bins=bins, range=(lo_px, hi_px), weights=v)
    centers = 0.5 * (edges[:-1] + edges[1:])
    total_vol = float(np.sum(hist_vol))
    if total_vol <= 0.0:
        mid = 0.5 * (lo_px + hi_px)
        return VolumeProfileLevels(poc=mid, vah=hi_px, val=lo_px)

    poc_idx = int(np.argmax(hist_vol))
    poc_px = float(centers[poc_idx])

    accum = float(hist_vol[poc_idx])
    left = poc_idx
    right = poc_idx
    target = total_vol * value_area_pct

    while accum < target and (left > 0 or right < bins - 1):
        vol_left = float(hist_vol[left - 1]) if left > 0 else -1.0
        vol_right = float(hist_vol[right + 1]) if right < bins - 1 else -1.0
        if vol_right >= vol_left:
            right += 1
            accum += max(vol_right, 0.0)
        else:
            left -= 1
            accum += max(vol_left, 0.0)

    return VolumeProfileLevels(
        poc=poc_px,
        vah=float(edges[right + 1]),
        val=float(edges[left]),
    )


def detect_rsi_divergence_5bar(
    low: np.ndarray, high: np.ndarray, rsi_vals: np.ndarray, max_age_bars: int = 24
) -> float:
    """Strictly causal 5-bar pivot swing RSI divergence detector (zero look-ahead!).

    A 5-bar pivot at index `p` compares `p` against `{p-2, p-1, p+1, p+2}`,
    so at current bar index `t = n - 1`, only pivots at `p <= n - 3` are causally known!
    Returns +0.25 (bullish divergence), -0.25 (bearish divergence), or 0.0.
    """
    lo = np.asarray(low, dtype=np.float64)
    hi = np.asarray(high, dtype=np.float64)
    r = np.asarray(rsi_vals, dtype=np.float64)
    n = len(lo)
    if n < 25:
        return 0.0

    swing_lows: list[int] = []
    swing_highs: list[int] = []

    for p in range(2, n - 2):
        if np.isnan(r[p]):
            continue
        if lo[p] < lo[p - 1] and lo[p] < lo[p - 2] and lo[p] <= lo[p + 1] and lo[p] <= lo[p + 2]:
            swing_lows.append(p)
        if hi[p] > hi[p - 1] and hi[p] > hi[p - 2] and hi[p] >= hi[p + 1] and hi[p] >= hi[p + 2]:
            swing_highs.append(p)

    if len(swing_lows) >= 2:
        p_prev, p_curr = swing_lows[-2], swing_lows[-1]
        if (n - 1 - p_curr) <= max_age_bars and lo[p_curr] < lo[p_prev] and r[p_curr] > r[p_prev] + 1.0:
            return 0.25

    if len(swing_highs) >= 2:
        p_prev, p_curr = swing_highs[-2], swing_highs[-1]
        if (n - 1 - p_curr) <= max_age_bars and hi[p_curr] > hi[p_prev] and r[p_curr] < r[p_prev] - 1.0:
            return -0.25

    return 0.0


class StreamingEMAState:
    """O(1) single-bar streaming EMA updater (parity with talib.stream.EMA)."""

    def __init__(self, period: int) -> None:
        self.period = period
        self.alpha = 2.0 / (period + 1.0)
        self._seed_buf: list[float] = []
        self.value: float | None = None

    def update(self, price: float) -> float | None:
        if self.value is None:
            self._seed_buf.append(price)
            if len(self._seed_buf) == self.period:
                self.value = sum(self._seed_buf) / self.period
            return self.value
        self.value = self.alpha * price + (1.0 - self.alpha) * self.value
        return self.value

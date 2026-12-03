"""V15 Causal Technical Indicators & Price-Action Filters.

Implements the five chart playbooks supplied by the user with strict zero look-ahead
bias (every output at index `i` depends solely on `bars[:i+1]`):
1. Scalping suite: 5/9 EMA Crossover, Rolling Session VWAP Cross, Bollinger Bands (20, 2), CCI (20).
2. Avoid-to-Trade-News Spike Cool-Down Filter: suppresses entries during chaotic news spikes
   and re-enables entries only after pullback + key-level retest once volatility normalizes.
3. Strong Reversal: Trendline break + Engulfing candle + LH/LL + Flag breakdown/breakout.
4. Support/Resistance Break & Retest rejection detector.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

import numpy as np

Direction = Literal["LONG", "SHORT", "NEUTRAL"]


@dataclass(frozen=True)
class V15SignalSnapshot:
    """Causal V15 signal evaluation at bar `i`."""

    ema_5_9_cross: Direction
    vwap_cross: Direction
    bollinger_signal: Direction
    cci_20_signal: Direction
    cci_20_value: float
    news_spike_blocked: bool
    news_cooldown_retest: Direction
    strong_reversal: Direction
    support_break_retest: Direction
    composite_score: float


def compute_ema_array(values: np.ndarray, period: int) -> np.ndarray:
    """Causal exponential moving average."""
    n = len(values)
    out = np.empty(n, dtype=np.float64)
    if n == 0:
        return out
    alpha = 2.0 / (period + 1.0)
    out[0] = float(values[0])
    for i in range(1, n):
        out[i] = alpha * float(values[i]) + (1.0 - alpha) * out[i - 1]
    return out


def ema_5_9_crossover(closes: np.ndarray) -> tuple[np.ndarray, np.ndarray, list[Direction]]:
    """5 EMA & 9 EMA crossover signal at each bar (strictly causal)."""
    ema5 = compute_ema_array(closes, 5)
    ema9 = compute_ema_array(closes, 9)
    n = len(closes)
    signals: list[Direction] = ["NEUTRAL"] * n
    for i in range(1, n):
        if ema5[i - 1] <= ema9[i - 1] and ema5[i] > ema9[i]:
            signals[i] = "LONG"
        elif ema5[i - 1] >= ema9[i - 1] and ema5[i] < ema9[i]:
            signals[i] = "SHORT"
        elif ema5[i] > ema9[i] and closes[i] > ema5[i]:
            signals[i] = "LONG"
        elif ema5[i] < ema9[i] and closes[i] < ema5[i]:
            signals[i] = "SHORT"
    return ema5, ema9, signals


def rolling_vwap(
    highs: np.ndarray,
    lows: np.ndarray,
    closes: np.ndarray,
    volumes: np.ndarray,
    window: int = 24,
) -> tuple[np.ndarray, list[Direction]]:
    """Causal rolling session VWAP and price cross signals."""
    n = len(closes)
    typical = (highs + lows + closes) / 3.0
    vol = np.where(volumes > 0, volumes, 1.0)
    vwap = np.empty(n, dtype=np.float64)
    signals: list[Direction] = ["NEUTRAL"] * n
    for i in range(n):
        start = max(0, i - window + 1)
        v_slice = vol[start : i + 1]
        tp_slice = typical[start : i + 1]
        denom = float(np.sum(v_slice))
        vwap[i] = float(np.sum(tp_slice * v_slice) / denom) if denom > 0 else float(closes[i])
        if i > 0:
            if closes[i - 1] <= vwap[i - 1] and closes[i] > vwap[i]:
                signals[i] = "LONG"
            elif closes[i - 1] >= vwap[i - 1] and closes[i] < vwap[i]:
                signals[i] = "SHORT"
    return vwap, signals


def bollinger_bands_20_2(
    closes: np.ndarray,
    period: int = 20,
    std_mult: float = 2.0,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, list[Direction]]:
    """Bollinger Bands (20, 2) Lower-Band Long / Upper-Band Short touch signals."""
    n = len(closes)
    mid = np.empty(n, dtype=np.float64)
    upper = np.empty(n, dtype=np.float64)
    lower = np.empty(n, dtype=np.float64)
    signals: list[Direction] = ["NEUTRAL"] * n
    for i in range(n):
        start = max(0, i - period + 1)
        win = closes[start : i + 1]
        mu = float(np.mean(win))
        sd = float(np.std(win, ddof=0))
        mid[i] = mu
        upper[i] = mu + std_mult * sd
        lower[i] = mu - std_mult * sd
        if i >= period and sd > 0:
            if closes[i] <= lower[i]:
                signals[i] = "LONG"
            elif closes[i] >= upper[i]:
                signals[i] = "SHORT"
    return lower, mid, upper, signals


def cci_20_signal(
    highs: np.ndarray,
    lows: np.ndarray,
    closes: np.ndarray,
    period: int = 20,
) -> tuple[np.ndarray, list[Direction]]:
    """Commodity Channel Index (20) > +100 Long / < -100 Short momentum signal."""
    n = len(closes)
    tp = (highs + lows + closes) / 3.0
    cci = np.zeros(n, dtype=np.float64)
    signals: list[Direction] = ["NEUTRAL"] * n
    for i in range(n):
        start = max(0, i - period + 1)
        win = tp[start : i + 1]
        sma = float(np.mean(win))
        mad = float(np.mean(np.abs(win - sma)))
        if mad > 1e-12:
            cci[i] = (float(tp[i]) - sma) / (0.015 * mad)
        if i >= period:
            if cci[i] > 100.0:
                signals[i] = "LONG"
            elif cci[i] < -100.0:
                signals[i] = "SHORT"
    return cci, signals


def news_spike_cooldown_filter(
    opens: np.ndarray,
    highs: np.ndarray,
    lows: np.ndarray,
    closes: np.ndarray,
    atr: np.ndarray,
    cooldown_bars: int = 4,
) -> tuple[list[bool], list[Direction]]:
    """Avoid-to-Trade-News filter.

    Blocks chaotic impulse candles (`range > 2.4 * atr` or `|body| > 1.8 * atr`)
    and waits `cooldown_bars` for price to pull back and retest the pre-spike key level.
    """
    n = len(closes)
    blocked = [False] * n
    retest_dir: list[Direction] = ["NEUTRAL"] * n
    last_spike_idx = -999
    spike_dir: Direction = "NEUTRAL"
    key_level = 0.0

    for i in range(1, n):
        cur_atr = max(float(atr[i]), 1e-9)
        bar_range = float(highs[i] - lows[i])
        body = float(closes[i] - opens[i])
        if bar_range > 2.4 * cur_atr or abs(body) > 1.8 * cur_atr:
            last_spike_idx = i
            spike_dir = "SHORT" if body < 0 else "LONG"
            key_level = float(closes[i - 1])
            blocked[i] = True
            continue

        bars_since = i - last_spike_idx
        if 1 <= bars_since <= cooldown_bars:
            blocked[i] = True
        elif cooldown_bars < bars_since <= cooldown_bars + 8 and spike_dir != "NEUTRAL":
            tol = 0.45 * cur_atr
            if spike_dir == "SHORT" and abs(float(highs[i]) - key_level) <= tol and closes[i] < opens[i]:
                retest_dir[i] = "SHORT"
            elif spike_dir == "LONG" and abs(float(lows[i]) - key_level) <= tol and closes[i] > opens[i]:
                retest_dir[i] = "LONG"

    return blocked, retest_dir


def trendline_engulfing_flag_reversal(
    opens: np.ndarray,
    highs: np.ndarray,
    lows: np.ndarray,
    closes: np.ndarray,
    lookback: int = 12,
) -> list[Direction]:
    """Strong Reversal detector: Engulfing + LH/LL or HL/HH structure + flag break."""
    n = len(closes)
    signals: list[Direction] = ["NEUTRAL"] * n
    for i in range(lookback + 2, n):
        prev_body = float(closes[i - 1] - opens[i - 1])
        cur_body = float(closes[i] - opens[i])

        bearish_engulf = prev_body > 0 and cur_body < 0 and abs(cur_body) > abs(prev_body) * 1.05
        bullish_engulf = prev_body < 0 and cur_body > 0 and abs(cur_body) > abs(prev_body) * 1.05

        recent_high = float(np.max(highs[i - lookback : i]))
        recent_low = float(np.min(lows[i - lookback : i]))
        mid_high = float(np.max(highs[i - 4 : i]))
        mid_low = float(np.min(lows[i - 4 : i]))

        if bearish_engulf and mid_high < recent_high and closes[i] < mid_low:
            signals[i] = "SHORT"
        elif bullish_engulf and mid_low > recent_low and closes[i] > mid_high:
            signals[i] = "LONG"
    return signals


def support_break_retest(
    opens: np.ndarray,
    highs: np.ndarray,
    lows: np.ndarray,
    closes: np.ndarray,
    atr: np.ndarray,
    lookback: int = 20,
) -> list[Direction]:
    """Support/Resistance Break & Retest rejection signal (causal)."""
    n = len(closes)
    signals: list[Direction] = ["NEUTRAL"] * n
    for i in range(lookback + 4, n):
        zone_low = float(np.min(lows[i - lookback : i - 3]))
        zone_high = float(np.max(highs[i - lookback : i - 3]))
        cur_atr = max(float(atr[i]), 1e-9)
        tol = 0.4 * cur_atr

        broke_support = float(np.min(closes[i - 3 : i])) < zone_low
        retest_support_reject = abs(float(highs[i]) - zone_low) <= tol and closes[i] < opens[i] and closes[i] < zone_low
        if broke_support and retest_support_reject:
            signals[i] = "SHORT"
            continue

        broke_res = float(np.max(closes[i - 3 : i])) > zone_high
        retest_res_reject = abs(float(lows[i]) - zone_high) <= tol and closes[i] > opens[i] and closes[i] > zone_high
        if broke_res and retest_res_reject:
            signals[i] = "LONG"
    return signals


def evaluate_v15_series(
    opens: np.ndarray,
    highs: np.ndarray,
    lows: np.ndarray,
    closes: np.ndarray,
    volumes: np.ndarray,
    atr: np.ndarray,
) -> list[V15SignalSnapshot]:
    """Evaluate all V15 indicators causally across a full OHLCV series."""
    _, _, ema_sig = ema_5_9_crossover(closes)
    _, vwap_sig = rolling_vwap(highs, lows, closes, volumes, window=24)
    _, _, _, bb_sig = bollinger_bands_20_2(closes, period=20, std_mult=2.0)
    cci_vals, cci_sig = cci_20_signal(highs, lows, closes, period=20)
    news_blocked, news_retest = news_spike_cooldown_filter(opens, highs, lows, closes, atr)
    reversal_sig = trendline_engulfing_flag_reversal(opens, highs, lows, closes)
    retest_sig = support_break_retest(opens, highs, lows, closes, atr)

    snapshots: list[V15SignalSnapshot] = []
    for i in range(len(closes)):
        score = 0.0
        for sig, weight in (
            (ema_sig[i], 1.0),
            (vwap_sig[i], 1.15),
            (bb_sig[i], 0.9),
            (cci_sig[i], 1.0),
            (news_retest[i], 1.4),
            (reversal_sig[i], 1.35),
            (retest_sig[i], 1.35),
        ):
            if sig == "LONG":
                score += weight
            elif sig == "SHORT":
                score -= weight

        snapshots.append(
            V15SignalSnapshot(
                ema_5_9_cross=ema_sig[i],
                vwap_cross=vwap_sig[i],
                bollinger_signal=bb_sig[i],
                cci_20_signal=cci_sig[i],
                cci_20_value=round(float(cci_vals[i]), 2),
                news_spike_blocked=news_blocked[i],
                news_cooldown_retest=news_retest[i],
                strong_reversal=reversal_sig[i],
                support_break_retest=retest_sig[i],
                composite_score=round(score, 3),
            )
        )
    return snapshots

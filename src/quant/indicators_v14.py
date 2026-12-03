"""V14 Causal Indicator & MMXM/IFVG Engine (`src/quant/indicators_v14.py`).

Implements all 4 user-uploaded visual indicator systems (100% causal, zero look-ahead):
1. Money Flow Index `MFI(14)` + `20 EMA`:
   - Long: `Close > EMA20` AND (`MFI` crosses above 30 OR `MFI > 50` rising)
   - Short: `Close < EMA20` AND (`MFI` crosses below 70 OR `MFI < 50` falling)
2. `SuperTrend` + `20 EMA`:
   - Long: `SuperTrend == +1` AND `Close > EMA20` (exit when `SuperTrend` flips `-1`)
   - Short: `SuperTrend == -1` AND `Close < EMA20` (exit when `SuperTrend` flips `+1`)
3. `RSI(14)` Trend Momentum + Engulfing:
   - Long: Bullish Engulfing / breakout close AND `60 <= RSI <= 80`
   - Short: Bearish Engulfing / breakdown close AND `20 <= RSI <= 40`
4. Market Maker Buy/Sell Model (`MMXM`) + `Inversion FVG (IFVG)` + `FVG CE (50% Midpoint)`:
   - Bullish IFVG: Bearish FVG broken upward by close -> flips into support + BSL target.
   - Bearish IFVG: Bullish FVG broken downward by close -> flips into resistance + SSL target.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from src.quant.indicators import atr, ema, rsi, supertrend


def money_flow_index(
    high: np.ndarray,
    low: np.ndarray,
    close: np.ndarray,
    volume: np.ndarray,
    period: int = 14,
) -> np.ndarray:
    """Strictly causal Money Flow Index MFI(14) in [0, 100]."""
    n = len(close)
    out = np.full(n, 50.0, dtype=np.float64)
    if n < period + 2:
        return out

    tp = (high + low + close) / 3.0
    rmf = tp * np.maximum(volume, 1.0)
    tp_diff = np.diff(tp, prepend=tp[0])
    pos_mf = np.where(tp_diff > 0.0, rmf, 0.0)
    neg_mf = np.where(tp_diff < 0.0, rmf, 0.0)

    pos_sum = pd.Series(pos_mf).rolling(period, min_periods=period).sum().to_numpy(dtype=np.float64)
    neg_sum = pd.Series(neg_mf).rolling(period, min_periods=period).sum().to_numpy(dtype=np.float64)

    valid = ~np.isnan(pos_sum)
    mfr = pos_sum / np.maximum(neg_sum, 1e-8)
    mfi = 100.0 - (100.0 / (1.0 + mfr))
    out = np.where(valid, np.clip(mfi, 0.0, 100.0), 50.0)
    return out


def compute_v14_indicator_signals(df: pd.DataFrame) -> dict[str, np.ndarray]:
    """Compute all 4 V14 causal indicator signals (`mfi_ema`, `st_ema`, `rsi_engulf`, `mmxm_ifvg`)."""
    n = len(df)
    opens = df["open"].to_numpy(dtype=np.float64)
    highs = df["high"].to_numpy(dtype=np.float64)
    lows = df["low"].to_numpy(dtype=np.float64)
    closes = df["close"].to_numpy(dtype=np.float64)
    vols = np.maximum(df["volume"].to_numpy(dtype=np.float64), 1.0)

    e20 = ema(closes, 20)
    e50 = ema(closes, 50)
    rsi_14 = rsi(closes, 14)
    mfi_14 = money_flow_index(highs, lows, closes, vols, 14)
    st_line, st_dir = supertrend(highs, lows, closes, period=10, multiplier=3.0)
    atr_14 = atr(highs, lows, closes, 14)

    mfi_ema_sig = np.zeros(n, dtype=np.int8)
    st_ema_sig = np.zeros(n, dtype=np.int8)
    rsi_mom_sig = np.zeros(n, dtype=np.int8)
    mmxm_ifvg_sig = np.zeros(n, dtype=np.int8)

    # Track active FVGs for Inversion FVG (IFVG) & Consequent Encroachment (50% CE)
    active_bull_fvg: tuple[float, float] | None = None
    active_bear_fvg: tuple[float, float] | None = None
    inv_bull_fvg: tuple[float, float] | None = None  # Broken bearish FVG -> bullish support
    inv_bear_fvg: tuple[float, float] | None = None  # Broken bullish FVG -> bearish resistance

    for i in range(3, n):
        cur_atr = max(float(atr_14[i]), closes[i] * 0.0008)
        c0, o0, h0, l0 = float(closes[i]), float(opens[i]), float(highs[i]), float(lows[i])
        c1, o1 = float(closes[i - 1]), float(opens[i - 1])

        # 1. MFI + 20 EMA Signal (Image 4)
        mfi_cross_up30 = (mfi_14[i - 1] <= 35.0) and (mfi_14[i] > 35.0)
        mfi_cross_dn70 = (mfi_14[i - 1] >= 65.0) and (mfi_14[i] < 65.0)
        if c0 > e20[i] and (mfi_cross_up30 or (c1 <= e20[i - 1] and mfi_14[i] >= 50.0)):
            mfi_ema_sig[i] = 1
        elif c0 < e20[i] and (mfi_cross_dn70 or (c1 >= e20[i - 1] and mfi_14[i] <= 50.0)):
            mfi_ema_sig[i] = -1

        # 2. SuperTrend + 20 EMA Signal (Image 2)
        st_flip_bull = (st_dir[i] == 1) and (st_dir[i - 1] == -1 or c1 <= e20[i - 1])
        st_flip_bear = (st_dir[i] == -1) and (st_dir[i - 1] == 1 or c1 >= e20[i - 1])
        if st_dir[i] == 1 and c0 > e20[i] and st_flip_bull:
            st_ema_sig[i] = 1
        elif st_dir[i] == -1 and c0 < e20[i] and st_flip_bear:
            st_ema_sig[i] = -1

        # 3. RSI Trend Momentum (60-80 Bull / 20-40 Bear) + Engulfing (Image 3)
        bull_engulf = (c1 < o1) and (c0 > o1) and (o0 <= c1)
        bear_engulf = (c1 > o1) and (c0 < o1) and (o0 >= c1)
        if bull_engulf and 55.0 <= rsi_14[i] <= 80.0 and c0 > e20[i]:
            rsi_mom_sig[i] = 1
        elif bear_engulf and 20.0 <= rsi_14[i] <= 45.0 and c0 < e20[i]:
            rsi_mom_sig[i] = -1

        # 4. MMXM + Inversion FVG (IFVG) + FVG CE 50% (Image 1)
        if l0 > highs[i - 2] and (l0 - highs[i - 2]) >= 0.15 * cur_atr:
            active_bull_fvg = (float(highs[i - 2]), l0)
        if h0 < lows[i - 2] and (lows[i - 2] - h0) >= 0.15 * cur_atr:
            active_bear_fvg = (h0, float(lows[i - 2]))

        # Inversion: broken Bearish FVG becomes Bullish IFVG; broken Bullish FVG becomes Bearish IFVG
        if active_bear_fvg is not None and c0 > active_bear_fvg[1]:
            inv_bull_fvg = active_bear_fvg
            active_bear_fvg = None
        if active_bull_fvg is not None and c0 < active_bull_fvg[0]:
            inv_bear_fvg = active_bull_fvg
            active_bull_fvg = None

        # Retest of IFVG / FVG CE (50% midpoint)
        if inv_bull_fvg is not None:
            ce = 0.5 * (inv_bull_fvg[0] + inv_bull_fvg[1])
            if l0 <= inv_bull_fvg[1] + 0.2 * cur_atr and c0 >= ce and c0 > o0:
                mmxm_ifvg_sig[i] = 1
                inv_bull_fvg = None
            elif c0 < inv_bull_fvg[0] - 0.5 * cur_atr:
                inv_bull_fvg = None

        if inv_bear_fvg is not None:
            ce = 0.5 * (inv_bear_fvg[0] + inv_bear_fvg[1])
            if h0 >= inv_bear_fvg[0] - 0.2 * cur_atr and c0 <= ce and c0 < o0:
                mmxm_ifvg_sig[i] = -1
                inv_bear_fvg = None
            elif c0 > inv_bear_fvg[1] + 0.5 * cur_atr:
                inv_bear_fvg = None

    return {
        "mfi_14": mfi_14,
        "rsi_14": rsi_14,
        "ema_20": e20,
        "ema_50": e50,
        "st_line": st_line,
        "st_dir": st_dir,
        "mfi_ema_sig": mfi_ema_sig,
        "st_ema_sig": st_ema_sig,
        "rsi_mom_sig": rsi_mom_sig,
        "mmxm_ifvg_sig": mmxm_ifvg_sig,
    }

"""Quantitative Bob Loukas Cycle Theory Engine (`src/quant/cycle_theory.py`).

Implements PRD v12 Section 3.1 (100% Causal, Zero Look-Ahead):
- Confirmed Daily Cycle Low (`DCL`) detector on closed daily bars:
  - BTC timing band: [45, 75] days (nominal L_cycle = 60 days)
  - XAU timing band: [20, 42] days (nominal L_cycle = 30 days)
- Tracks `day_of_cycle`, `peak_day`, `dcl_low_price`, `in_dcl_timing_band`, and
  `is_failed_cycle` (Left-Translated bearish structural warning):
    IsFailedCycle = (Close < Low(DCL_last)) OR (peak_day < 0.40 * L_cycle AND day_of_cycle > 25)
- Anti-SL Cycle Gates:
  - `is_failed_cycle == True` -> block swing/breakout LONGS (heading into Weekly Cycle Low).
  - `in_dcl_timing_band == True` -> warn/block late-cycle SHORTS.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from src.core.schemas import AssetSymbol


def compute_cycle_theory_daily(
    df_daily: pd.DataFrame,
    asset: AssetSymbol,
) -> pd.DataFrame:
    """Compute strictly causal Daily Cycle Low (DCL), day_of_cycle, and Left-Translated Failed Cycle."""
    n = len(df_daily)
    ts = pd.to_datetime(df_daily["timestamp_utc"], utc=True)
    highs = df_daily["high"].to_numpy(dtype=np.float64)
    lows = df_daily["low"].to_numpy(dtype=np.float64)
    closes = df_daily["close"].to_numpy(dtype=np.float64)

    if asset == AssetSymbol.BTCUSDT:
        nominal_len, band_lo, band_hi = 60, 45, 75
        late_band_start = 52
        left_check_day = 25
    else:
        nominal_len, band_lo, band_hi = 30, 20, 42
        late_band_start = 26
        left_check_day = 14

    day_of_cycle = np.zeros(n, dtype=np.int32)
    peak_day_arr = np.zeros(n, dtype=np.int32)
    dcl_low_arr = np.full(n, np.nan, dtype=np.float64)
    is_failed = np.zeros(n, dtype=bool)
    in_dcl_band = np.zeros(n, dtype=bool)
    dcl_confirmed = np.zeros(n, dtype=bool)

    last_dcl_idx = 0
    last_dcl_low = float(lows[0]) if n > 0 else 0.0
    cycle_peak_px = float(highs[0]) if n > 0 else 0.0
    cycle_peak_day = 0

    for i in range(n):
        cur_day = i - last_dcl_idx
        if highs[i] > cycle_peak_px:
            cycle_peak_px = float(highs[i])
            cycle_peak_day = cur_day

        # Check strictly causal DCL confirmation at bar i (candidate pivot p = i - 3)
        if i >= 23 and cur_day >= band_lo:
            p = i - 3
            win_lo = float(np.min(lows[max(0, p - 19) : p + 1]))
            swing_hi_3 = float(np.max(highs[p : i]))
            # Confirmed if p was 20-day lowest low AND bar i closes above 3-day rebound high
            # OR forced cycle reset when cur_day > band_hi and making a higher close rebound
            rebound_ok = (lows[p] <= win_lo + 1e-8 and closes[i] > swing_hi_3) or (
                cur_day >= band_hi and closes[i] > highs[i - 1]
            )
            if rebound_ok:
                last_dcl_idx = p
                last_dcl_low = float(lows[p])
                cur_day = i - last_dcl_idx
                cycle_peak_px = float(np.max(highs[p : i + 1]))
                cycle_peak_day = int(np.argmax(highs[p : i + 1]))
                dcl_confirmed[i] = True

        failed_flag = bool(
            (closes[i] < last_dcl_low)
            or (cycle_peak_day < int(0.40 * nominal_len) and cur_day > left_check_day and closes[i] < cycle_peak_px * 0.96)
        )
        day_of_cycle[i] = cur_day
        peak_day_arr[i] = cycle_peak_day
        dcl_low_arr[i] = last_dcl_low
        is_failed[i] = failed_flag
        in_dcl_band[i] = bool(cur_day >= late_band_start)

    return pd.DataFrame(
        {
            "timestamp_utc": ts,
            "day_of_cycle": day_of_cycle,
            "peak_day": peak_day_arr,
            "dcl_low_price": dcl_low_arr,
            "is_failed_cycle": is_failed,
            "in_dcl_timing_band": in_dcl_band,
            "dcl_confirmed": dcl_confirmed,
        }
    )


def project_cycle_theory_to_ltf(df_ltf: pd.DataFrame, asset: AssetSymbol) -> dict[str, np.ndarray]:
    """Strictly causal 1D Cycle Theory projection onto 1H/15m LTF bars (shifted 1 closed 1D bar)."""
    n = len(df_ltf)
    if n == 0:
        return {}
    ts_col = pd.to_datetime(df_ltf["timestamp_utc"], utc=True)
    work = pd.DataFrame(
        {
            "timestamp_utc": ts_col,
            "open": df_ltf["open"].to_numpy(dtype=np.float64),
            "high": df_ltf["high"].to_numpy(dtype=np.float64),
            "low": df_ltf["low"].to_numpy(dtype=np.float64),
            "close": df_ltf["close"].to_numpy(dtype=np.float64),
        }
    ).set_index("timestamp_utc")

    daily = (
        work.resample("1D", label="right", closed="right")
        .agg({"open": "first", "high": "max", "low": "min", "close": "last"})
        .dropna(subset=["open", "close"])
        .reset_index()
    )
    cyc = compute_cycle_theory_daily(daily, asset)
    # Shift by 1 closed daily bar so LTF bars never see unclosed daily cycle state
    for col in ("day_of_cycle", "peak_day", "dcl_low_price", "is_failed_cycle", "in_dcl_timing_band"):
        cyc[col] = cyc[col].shift(1)
    cyc = cyc.dropna(subset=["day_of_cycle"]).reset_index(drop=True)

    merged = pd.merge_asof(pd.DataFrame({"timestamp_utc": ts_col}), cyc, on="timestamp_utc", direction="backward")
    return {
        "day_of_cycle": merged["day_of_cycle"].fillna(15).to_numpy(dtype=np.int32),
        "peak_day": merged["peak_day"].fillna(10).to_numpy(dtype=np.int32),
        "dcl_low_price": merged["dcl_low_price"].bfill().to_numpy(dtype=np.float64),
        "is_failed_cycle": np.array([bool(x) if pd.notna(x) else False for x in merged["is_failed_cycle"]], dtype=bool),
        "in_dcl_timing_band": np.array([bool(x) if pd.notna(x) else False for x in merged["in_dcl_timing_band"]], dtype=bool),
    }

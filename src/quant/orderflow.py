"""Institutional Order Flow & Microstructure Engine (XAU VWAP/OBV/VP & BTC CVD/OI/Funding).

Implements exact equations in PRD Section 6.4.
"""

from __future__ import annotations

import math

import numpy as np

from src.core.schemas import OHLCVBar
from src.quant.indicators import anchored_vwap, atr, obv, sma, volume_profile


def compute_xau_orderflow_score(bars: list[OHLCVBar]) -> float:
    """PRD Section 6.4 Gold (XAU/USD) Order Flow Score:
    v_vwap = tanh((C_t - VWAP_t) / ATR_14_t)
    RVOL_t = V_t / SMA_20(V)
    S_flow_XAU = clip(0.5 * v_vwap + 0.3 * sign(delta_OBV_10) * min(RVOL_t / 1.5, 1) + 0.2 * v_VP, -1, 1)
    """
    if len(bars) < 25:
        return 0.0

    high = np.array([b.high for b in bars], dtype=np.float64)
    low = np.array([b.low for b in bars], dtype=np.float64)
    close = np.array([b.close for b in bars], dtype=np.float64)
    vol = np.array([b.volume for b in bars], dtype=np.float64)

    # Reset VWAP at daily UTC midnight (00:00) or weekly open
    reset_mask = np.zeros(len(bars), dtype=bool)
    for i in range(1, len(bars)):
        if bars[i].timestamp_utc.date() != bars[i - 1].timestamp_utc.date():
            reset_mask[i] = True

    vwap_arr = anchored_vwap(high, low, close, vol, anchor_reset_mask=reset_mask)
    atr_arr = atr(high, low, close, period=14)
    cur_atr = float(atr_arr[-1]) if not np.isnan(atr_arr[-1]) and atr_arr[-1] > 0 else max(close[-1] * 0.003, 1e-6)

    v_vwap = math.tanh((float(close[-1]) - float(vwap_arr[-1])) / cur_atr)

    obv_arr = obv(close, vol)
    delta_obv_10 = float(obv_arr[-1] - obv_arr[-11]) if len(obv_arr) >= 11 else 0.0
    obv_sign = 1.0 if delta_obv_10 > 0 else (-1.0 if delta_obv_10 < 0 else 0.0)

    vol_sma20 = sma(vol, 20)
    denom = float(vol_sma20[-1]) if not np.isnan(vol_sma20[-1]) and vol_sma20[-1] > 0 else max(float(np.mean(vol)), 1e-6)
    rvol_t = float(vol[-1]) / denom

    vp = volume_profile(close[-72:], vol[-72:], bins=24, value_area_pct=0.70)
    last_px = float(close[-1])
    if last_px > vp.vah and rvol_t > 1.3:
        v_vp = 1.0
    elif last_px < vp.val and rvol_t > 1.3:
        v_vp = -1.0
    elif last_px >= vp.poc:
        v_vp = 0.35
    else:
        v_vp = -0.35

    score = (
        0.50 * v_vwap
        + 0.30 * obv_sign * min(rvol_t / 1.5, 1.0)
        + 0.20 * v_vp
    )
    return float(np.clip(score, -1.0, 1.0))


def compute_btc_cvd_series(bars: list[OHLCVBar]) -> np.ndarray:
    """CVD_t = CVD_{t-1} + (V_taker_buy,t - V_taker_sell,t)."""
    deltas = np.array(
        [b.taker_buy_volume - b.taker_sell_volume for b in bars],
        dtype=np.float64,
    )
    return np.cumsum(deltas)


def compute_btc_funding_zscore(bars: list[OHLCVBar]) -> float:
    """z_FR = (FR_t - mu_{FR,30d}) / sigma_{FR,30d}."""
    rates = [b.funding_rate for b in bars if b.funding_rate is not None]
    if len(rates) < 5:
        return 0.0
    arr = np.asarray(rates, dtype=np.float64)
    mu = float(np.mean(arr[:-1])) if len(arr) > 2 else float(np.mean(arr))
    sd = float(np.std(arr, ddof=0))
    if sd < 1e-9:
        return 0.0
    return float((arr[-1] - mu) / sd)


def compute_btc_orderflow_score(bars: list[OHLCVBar]) -> tuple[float, float]:
    """PRD Section 6.4 Bitcoin (BTC/USDT) Order Flow Score:
    S_flow_BTC = clip(0.45 * tanh(z_CVD) + 0.35 * s_OI_price - 0.20 * clip(z_FR / 3, -1, 1), -1, 1)
    Also applies crowded long squeeze contrarian dampening if z_FR > +2.0.
    Returns (s_flow_btc, z_fr).
    """
    if len(bars) < 26:
        return (0.0, 0.0)

    cvd = compute_btc_cvd_series(bars)
    lookback = min(24, len(cvd) - 1)
    cvd_slopes = np.diff(cvd)
    recent_24_delta = float(cvd[-1] - cvd[-1 - lookback])
    window_deltas = (
        cvd[lookback:] - cvd[:-lookback]
        if len(cvd) > lookback * 2
        else cvd_slopes
    )
    sd_cvd = max(float(np.std(window_deltas, ddof=0)), 1e-6)
    mu_cvd = float(np.mean(window_deltas))
    z_cvd = (recent_24_delta - mu_cvd) / sd_cvd

    delta_p = float(bars[-1].close - bars[-1 - min(6, len(bars) - 1)].close)
    oi_vals = [b.open_interest for b in bars if b.open_interest is not None]
    delta_oi = float(oi_vals[-1] - oi_vals[-min(6, len(oi_vals))]) if len(oi_vals) >= 6 else 0.0

    z_fr = compute_btc_funding_zscore(bars)

    # OI-Price regime classification (PRD Section 6.4.3)
    if delta_p > 0 and recent_24_delta > 0 and delta_oi > 0 and abs(z_fr) < 1.5:
        s_oi_price = 1.0  # Healthy spot-backed trend expansion
    elif delta_p > 0 and recent_24_delta <= 0 and delta_oi > 0:
        s_oi_price = -0.35  # Perp-driven absorption / divergence warning
    elif delta_p < 0 and recent_24_delta < 0 and delta_oi > 0:
        s_oi_price = -0.85  # Aggressive short build-up
    elif delta_p > 0 and delta_oi < 0:
        s_oi_price = 0.45  # Short-covering rally
    else:
        s_oi_price = 0.0

    raw = (
        0.45 * math.tanh(z_cvd)
        + 0.35 * s_oi_price
        - 0.20 * float(np.clip(z_fr / 3.0, -1.0, 1.0))
    )

    # Extra contrarian penalty if market is dangerously crowded long (z_FR > +2.0)
    if z_fr > 2.0 and raw > 0.0:
        raw -= 0.25

    return (float(np.clip(raw, -1.0, 1.0)), z_fr)

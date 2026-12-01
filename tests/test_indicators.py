"""Unit Tests for Technical Indicators vs Reference Mathematical Values (< 1e-6 tolerance)."""

from __future__ import annotations

import numpy as np

from src.quant.indicators import (
    StreamingEMAState,
    anchored_vwap,
    atr,
    bollinger_bands,
    detect_rsi_divergence_5bar,
    ema,
    keltner_channels,
    macd,
    obv,
    rsi,
    sma,
    supertrend,
    ttm_squeeze,
    volume_profile,
)


def _reference_ema(arr: np.ndarray, period: int) -> np.ndarray:
    out = np.full(len(arr), np.nan)
    alpha = 2.0 / (period + 1.0)
    out[period - 1] = np.mean(arr[:period])
    for i in range(period, len(arr)):
        out[i] = alpha * arr[i] + (1.0 - alpha) * out[i - 1]
    return out


def _reference_wilder_rsi(arr: np.ndarray, period: int = 14) -> np.ndarray:
    out = np.full(len(arr), np.nan)
    diff = np.diff(arr)
    gains = np.maximum(diff, 0.0)
    losses = np.maximum(-diff, 0.0)
    ag = float(np.mean(gains[:period]))
    al = float(np.mean(losses[:period]))
    out[period] = 100.0 - 100.0 / (1.0 + ag / al)
    for i in range(period, len(diff)):
        ag = (ag * (period - 1) + gains[i]) / period
        al = (al * (period - 1) + losses[i]) / period
        out[i + 1] = 100.0 - 100.0 / (1.0 + ag / al)
    return out


def test_sma_ema_and_streaming_parity() -> None:
    rng = np.random.default_rng(101)
    prices = 2800.0 + np.cumsum(rng.normal(0.0, 4.5, size=120))

    sma20 = sma(prices, 20)
    expected_last_sma = float(np.mean(prices[-20:]))
    assert abs(float(sma20[-1]) - expected_last_sma) < 1e-9

    ema50 = ema(prices, 50)
    ref_ema50 = _reference_ema(prices, 50)
    valid = ~np.isnan(ref_ema50)
    assert np.max(np.abs(ema50[valid] - ref_ema50[valid])) < 1e-9

    # Streaming O(1) EMA state must match vectorized EMA bar-by-bar
    stream_ema = StreamingEMAState(period=50)
    streamed_vals = [stream_ema.update(float(px)) for px in prices]
    assert streamed_vals[48] is None
    assert streamed_vals[49] is not None
    assert abs(float(streamed_vals[-1]) - float(ema50[-1])) < 1e-9


def test_rsi_macd_atr_bollinger_and_obv_precision() -> None:
    rng = np.random.default_rng(202)
    close = 85000.0 + np.cumsum(rng.normal(25.0, 320.0, size=150))
    high = close + np.abs(rng.normal(120.0, 40.0, size=150))
    low = close - np.abs(rng.normal(120.0, 40.0, size=150))
    vol = rng.uniform(500.0, 2500.0, size=150)

    rsi14 = rsi(close, 14)
    ref_rsi14 = _reference_wilder_rsi(close, 14)
    valid_r = ~np.isnan(ref_rsi14)
    assert np.max(np.abs(rsi14[valid_r] - ref_rsi14[valid_r])) < 1e-9
    assert np.all((rsi14[valid_r] >= 0.0) & (rsi14[valid_r] <= 100.0))

    m_line, s_line, hist = macd(close, 12, 26, 9)
    valid_m = ~np.isnan(hist)
    assert valid_m.sum() > 100
    assert np.max(np.abs((m_line[valid_m] - s_line[valid_m]) - hist[valid_m])) < 1e-9

    atr14 = atr(high, low, close, 14)
    assert np.isnan(atr14[13])
    assert not np.isnan(atr14[14])
    assert float(atr14[-1]) > 0.0

    bb_up, bb_mid, bb_lo, bbw = bollinger_bands(close, 20, 2.0)
    expected_std = float(np.std(close[-20:], ddof=0))
    assert abs(float(bb_up[-1]) - (float(bb_mid[-1]) + 2.0 * expected_std)) < 1e-9
    assert abs(float(bb_lo[-1]) - (float(bb_mid[-1]) - 2.0 * expected_std)) < 1e-9
    assert float(bbw[-1]) > 0.0

    obv_arr = obv(close, vol)
    assert len(obv_arr) == len(close)
    expected_step = vol[-1] if close[-1] > close[-2] else (-vol[-1] if close[-1] < close[-2] else 0.0)
    assert abs(float(obv_arr[-1] - obv_arr[-2]) - float(expected_step)) < 1e-9


def test_supertrend_squeeze_vwap_volume_profile_and_divergence() -> None:
    n = 80
    t = np.arange(n, dtype=np.float64)
    close = 2700.0 + 3.0 * t + 4.0 * np.sin(t / 3.0)
    high = close + 5.0
    low = close - 5.0
    vol = np.full(n, 1000.0)

    st_line, st_dir = supertrend(high, low, close, period=10, multiplier=3.0)
    assert int(st_dir[-1]) == 1
    assert float(st_line[-1]) < float(close[-1])

    kc_up, kc_mid, kc_lo = keltner_channels(high, low, close, 20, 1.5)
    assert float(kc_up[-1]) > float(kc_mid[-1]) > float(kc_lo[-1])

    sqz_arr, sqz_rel = ttm_squeeze(high, low, close)
    assert sqz_arr.dtype == bool
    assert isinstance(sqz_rel, bool)

    reset_mask = np.zeros(n, dtype=bool)
    reset_mask[40] = True
    vwap = anchored_vwap(high, low, close, vol, anchor_reset_mask=reset_mask)
    # At index 40 (session reset), VWAP must equal exact typical price of bar 40
    p_typ_40 = (high[40] + low[40] + close[40]) / 3.0
    assert abs(float(vwap[40]) - float(p_typ_40)) < 1e-9

    vp = volume_profile(close, vol, bins=20, value_area_pct=0.70)
    assert vp.val <= vp.poc <= vp.vah

    # Construct synthetic bullish RSI divergence: lower price swing low with higher RSI
    low_div = np.full(40, 100.0)
    high_div = np.full(40, 105.0)
    rsi_div = np.full(40, 50.0)
    low_div[20] = 95.0
    rsi_div[20] = 28.0
    low_div[32] = 92.0  # lower low
    rsi_div[32] = 36.0  # higher RSI
    assert detect_rsi_divergence_5bar(low_div, high_div, rsi_div) == 0.25

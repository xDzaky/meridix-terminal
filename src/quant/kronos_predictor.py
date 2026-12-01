"""Async Kronos K-Line Forecast Wrapper (`src/quant/kronos_predictor.py`).

Implements PRD Section 6.7:
- Context window L = 256 bars (`1H` or `4H`), prediction horizon H = 12 bars
- S_kronos = tanh((C_hat_{t+H} - C_t) / (1.5 * ATR_14_t))
- Runs off the main event loop via `asyncio.to_thread` so hot-path streams never block.
"""

from __future__ import annotations

import asyncio
import math

import numpy as np

from src.core.schemas import OHLCVBar
from src.quant.indicators import atr
from vendor.kronos import KronosForecastResult, KronosKLineForecaster


class KronosPredictor:
    """Non-blocking wrapper around `vendor.kronos.KronosKLineForecaster`."""

    def __init__(self, context_window: int = 256, horizon: int = 12) -> None:
        self._forecaster = KronosKLineForecaster(context_window=context_window, horizon=horizon)

    def score_sync(self, bars: list[OHLCVBar]) -> tuple[float, KronosForecastResult]:
        if len(bars) < 20:
            last_px = bars[-1].close if bars else 0.0
            empty_res = KronosForecastResult(
                predicted_close=last_px,
                predicted_volatility=0.0,
                predicted_path=[last_px] * self._forecaster.horizon,
                context_bars_used=len(bars),
                model_backend="kronos-insufficient-bars",
            )
            return (0.0, empty_res)

        o_arr = np.array([b.open for b in bars], dtype=np.float64)
        h_arr = np.array([b.high for b in bars], dtype=np.float64)
        l_arr = np.array([b.low for b in bars], dtype=np.float64)
        c_arr = np.array([b.close for b in bars], dtype=np.float64)
        v_arr = np.array([b.volume for b in bars], dtype=np.float64)

        forecast = self._forecaster.predict(o_arr, h_arr, l_arr, c_arr, v_arr)
        atr_arr = atr(h_arr, l_arr, c_arr, period=14)
        cur_atr = (
            float(atr_arr[-1])
            if not np.isnan(atr_arr[-1]) and atr_arr[-1] > 0.0
            else max(float(c_arr[-1]) * 0.005, 1e-6)
        )

        raw_score = math.tanh((forecast.predicted_close - float(c_arr[-1])) / (1.5 * cur_atr))
        return (float(np.clip(raw_score, -1.0, 1.0)), forecast)

    async def score_async(self, bars: list[OHLCVBar]) -> tuple[float, KronosForecastResult]:
        return await asyncio.to_thread(self.score_sync, bars)

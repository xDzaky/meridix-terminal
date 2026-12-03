"""Causal TradingView Chart Auto-Annotation Engine (`chart_annotations.py`).

Generates strictly causal (zero look-ahead) visual structures directly from OHLCV bars
so both historical replay and live real-time charts automatically draw:
- `zones`: Order Blocks (`ADV OB`), Breaker Blocks (`BB`), Fair Value Gaps (`FVG`), and High-VP POC.
- `lines`: Buy-Side Liquidity (`BSL`), Sell-Side Liquidity (`SSL`), and Break of Structure (`BOS`).
- `positions`: TradingView-style Long/Short R:R boxes (Entry, SL red zone, TP green zone) + entry reasons.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from src.quant.indicators import atr
from src.quant.indicators_v15 import bollinger_bands_20_2, evaluate_v15_series
from src.quant.indicators_v16 import evaluate_v16_series


def generate_causal_chart_annotations(
    times: list[int],
    opens: np.ndarray,
    highs: np.ndarray,
    lows: np.ndarray,
    closes: np.ndarray,
    volumes: np.ndarray,
) -> dict[str, Any]:
    """Generate TradingView overlay annotations (OB, BB, FVG, BSL, SSL, BOS, R:R positions)."""
    n = len(closes)
    if n < 30:
        return {"zones": [], "lines": [], "positions": [], "bb_upper": [], "bb_lower": []}

    atr_arr = atr(highs, lows, closes, 14)
    bb_lo, _, bb_hi, _ = bollinger_bands_20_2(closes, period=20, std_mult=2.0)
    v15 = evaluate_v15_series(opens, highs, lows, closes, volumes, atr_arr)
    v16 = evaluate_v16_series(opens, highs, lows, closes, volumes, atr_arr)

    zones: list[dict[str, Any]] = []
    lines: list[dict[str, Any]] = []
    positions: list[dict[str, Any]] = []

    step_sec = max(60, times[-1] - times[-2]) if n >= 2 else 3600

    # 1. Causal Swing Highs (BSL), Swing Lows (SSL), and Break of Structure (BOS)
    swing_win = 6
    last_sh_idx = -1
    last_sl_idx = -1
    for i in range(swing_win, n - 1):
        # Strictly causal check: confirmed pivot at i - swing_win using bars[:i+1]
        p = i - swing_win
        if p >= swing_win:
            left_h = highs[p - swing_win : p]
            right_h = highs[p + 1 : i + 1]
            if highs[p] > float(np.max(left_h)) and highs[p] >= float(np.max(right_h)):
                if last_sh_idx == -1 or (p - last_sh_idx) >= 12:
                    end_idx = min(n - 1, p + 22)
                    lines.append(
                        {
                            "kind": "BSL",
                            "label": "BSL",
                            "t_start": times[p],
                            "t_end": times[end_idx],
                            "price": round(float(highs[p]), 2),
                        }
                    )
                    last_sh_idx = p

            left_l = lows[p - swing_win : p]
            right_l = lows[p + 1 : i + 1]
            if lows[p] < float(np.min(left_l)) and lows[p] <= float(np.min(right_l)):
                if last_sl_idx == -1 or (p - last_sl_idx) >= 12:
                    end_idx = min(n - 1, p + 22)
                    lines.append(
                        {
                            "kind": "SSL",
                            "label": "SSL",
                            "t_start": times[p],
                            "t_end": times[end_idx],
                            "price": round(float(lows[p]), 2),
                        }
                    )
                    last_sl_idx = p

    # 2. Causal Order Blocks (ADV OB), Fair Value Gaps (FVG), and Breaker Blocks (BB)
    last_zone_idx = -10
    for i in range(max(24, n - 180), n):
        cur_atr = max(float(atr_arr[i]), 1e-6)
        if i - last_zone_idx < 10:
            continue

        # Bullish FVG + Bullish ADV OB
        if float(lows[i]) > float(highs[i - 2]) + 0.15 * cur_atr and closes[i - 1] > opens[i - 1]:
            end_t = times[min(n - 1, i + 26)]
            zones.append(
                {
                    "kind": "FVG",
                    "label": "FVG",
                    "side": "LONG",
                    "t_start": times[i - 2],
                    "t_end": end_t,
                    "low": round(float(highs[i - 2]), 2),
                    "high": round(float(lows[i]), 2),
                }
            )
            # Origin bearish candle right before impulse = Bullish ADV OB
            ob_idx = max(0, i - 2)
            zones.append(
                {
                    "kind": "OB",
                    "label": "ADV OB",
                    "side": "LONG",
                    "t_start": times[ob_idx],
                    "t_end": times[min(n - 1, ob_idx + 34)],
                    "low": round(float(lows[ob_idx]), 2),
                    "high": round(float(highs[ob_idx]), 2),
                }
            )
            lines.append(
                {
                    "kind": "BOS",
                    "label": "BOS",
                    "t_start": times[max(0, i - 8)],
                    "t_end": times[i],
                    "price": round(float(highs[i - 2]), 2),
                }
            )
            last_zone_idx = i
            continue

        # Bearish FVG + Bearish ADV OB / Breaker
        if float(highs[i]) < float(lows[i - 2]) - 0.15 * cur_atr and closes[i - 1] < opens[i - 1]:
            end_t = times[min(n - 1, i + 26)]
            zones.append(
                {
                    "kind": "FVG",
                    "label": "FVG",
                    "side": "SHORT",
                    "t_start": times[i - 2],
                    "t_end": end_t,
                    "low": round(float(highs[i]), 2),
                    "high": round(float(lows[i - 2]), 2),
                }
            )
            ob_idx = max(0, i - 2)
            zones.append(
                {
                    "kind": "BB" if v16[i].ob_fvg_bos_retrace != "NEUTRAL" else "OB",
                    "label": "BB" if v16[i].ob_fvg_bos_retrace != "NEUTRAL" else "ADV OB",
                    "side": "SHORT",
                    "t_start": times[ob_idx],
                    "t_end": times[min(n - 1, ob_idx + 34)],
                    "low": round(float(lows[ob_idx]), 2),
                    "high": round(float(highs[ob_idx]), 2),
                }
            )
            lines.append(
                {
                    "kind": "BOS",
                    "label": "BOS",
                    "t_start": times[max(0, i - 8)],
                    "t_end": times[i],
                    "price": round(float(lows[i - 2]), 2),
                }
            )
            last_zone_idx = i

    # 3. Current High-VP POC Zone (latest bar)
    if n > 50:
        cur_poc = v16[-1].poc_price
        cur_atr = max(float(atr_arr[-1]), 1e-6)
        zones.append(
            {
                "kind": "POC",
                "label": f"High VP (POC {cur_poc:.2f})",
                "side": "NEUTRAL",
                "t_start": times[max(0, n - 48)],
                "t_end": times[-1] + step_sec * 6,
                "low": round(cur_poc - 0.25 * cur_atr, 2),
                "high": round(cur_poc + 0.25 * cur_atr, 2),
            }
        )

    # 4. Causal Historical + Real-Time Entry Signal R:R Position Boxes
    last_pos_idx = -12
    for i in range(max(30, n - 160), n):
        if i - last_pos_idx < 14:
            continue
        if v15[i].news_spike_blocked:
            continue

        s15 = v15[i]
        s16 = v16[i]
        bull_reasons: list[str] = []
        bear_reasons: list[str] = []
        for nm, val in (
            ("5/9 EMA", s15.ema_5_9_cross),
            ("VWAP", s15.vwap_cross),
            ("CCI20", s15.cci_20_signal),
            ("NewsRetest", s15.news_cooldown_retest),
            ("ReversalFlag", s15.strong_reversal),
            ("BreakRetest", s15.support_break_retest),
            ("DoubleTop/Bot", s16.double_top_bottom_retest),
            ("OB+FVG+BOS", s16.ob_fvg_bos_retrace),
            ("High-VP", s16.vp_trendline_break_retest),
            ("MA100+VP", s16.ma100_vp_confluence),
        ):
            if val == "LONG":
                bull_reasons.append(nm)
            elif val == "SHORT":
                bear_reasons.append(nm)

        side = ""
        reasons: list[str] = []
        if len(bull_reasons) >= 2 and len(bull_reasons) > len(bear_reasons):
            side = "LONG"
            reasons = bull_reasons
        elif len(bear_reasons) >= 2 and len(bear_reasons) > len(bull_reasons):
            side = "SHORT"
            reasons = bear_reasons
        else:
            continue

        cur_atr = max(float(atr_arr[i]), float(closes[i]) * 0.001)
        ent = float(closes[i])
        sd = 1.8 * cur_atr
        sl = ent - sd if side == "LONG" else ent + sd
        tp = ent + 2.6 * sd if side == "LONG" else ent - 2.6 * sd
        t_end = times[min(n - 1, i + 12)] if i + 12 < n else times[-1] + step_sec * 8
        positions.append(
            {
                "side": side,
                "t_start": times[i],
                "t_end": t_end,
                "entry": round(ent, 2),
                "sl": round(sl, 2),
                "tp": round(tp, 2),
                "label": f"{side} ({len(reasons)}x)",
                "reason": " + ".join(reasons[:4]),
            }
        )
        last_pos_idx = i

    return {
        "zones": zones[-18:],
        "lines": lines[-16:],
        "positions": positions[-10:],
        "bb_upper": [round(float(x), 2) for x in bb_hi],
        "bb_lower": [round(float(x), 2) for x in bb_lo],
    }

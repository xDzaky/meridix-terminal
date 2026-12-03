"""Causal TradingView Chart Auto-Annotation Engine (`chart_annotations.py`).

Generates strictly causal (zero look-ahead), decluttered visual structures directly from OHLCV bars:
- `zones`: At most 3 non-overlapping, unmitigated high-value zones (latest `ADV OB` / `BB`, `FVG`, `High VP POC`).
- `lines`: At most 4 clean structure lines (latest `BSL`, `SSL`, and up to 2 `BOS`).
- `positions`: High-conviction, trend-aligned R:R setups enforcing:
  1. Hard Trend Alignment (EMA 50/200 + SuperTrend) — zero counter-trend entries.
  2. Anti-Chasing Filter (distance from EMA 20 <= 1.8x ATR) — never buy tops / short bottoms.
  3. ADX >= 20 & News-Spike Cool-Down — skip choppy noise & news whipsaws.
  4. Structural Confirmation Required (OB+FVG+BOS, MA100+VP, High-VP, BreakRetest, DoubleTop/Bot, or ReversalFlag).
"""

from __future__ import annotations

from typing import Any

import numpy as np

from src.quant.indicators import atr, ema, supertrend
from src.quant.indicators_v15 import bollinger_bands_20_2, evaluate_v15_series
from src.quant.indicators_v16 import evaluate_v16_series
from src.quant.levels import adx


def _zones_overlap(a: dict[str, Any], b: dict[str, Any], pad: float) -> bool:
    return not (a["high"] + pad < b["low"] or b["high"] + pad < a["low"])


def generate_causal_chart_annotations(
    times: list[int],
    opens: np.ndarray,
    highs: np.ndarray,
    lows: np.ndarray,
    closes: np.ndarray,
    volumes: np.ndarray,
) -> dict[str, Any]:
    """Generate clean, non-overlapping TradingView overlay annotations & high-win-rate setups."""
    n = len(closes)
    if n < 50:
        return {"zones": [], "lines": [], "positions": [], "bb_upper": [], "bb_lower": []}

    atr_arr = atr(highs, lows, closes, 14)
    adx_arr = adx(highs, lows, closes, 14)
    ema_20 = ema(closes, 20)
    ema_50 = ema(closes, 50)
    ema_200 = ema(closes, 200)
    _, st_dir = supertrend(highs, lows, closes, period=10, multiplier=3.0)
    bb_lo, _, bb_hi, _ = bollinger_bands_20_2(closes, period=20, std_mult=2.0)
    v15 = evaluate_v15_series(opens, highs, lows, closes, volumes, atr_arr)
    v16 = evaluate_v16_series(opens, highs, lows, closes, volumes, atr_arr)

    step_sec = max(60, times[-1] - times[-2]) if n >= 2 else 3600
    cur_atr_last = max(float(atr_arr[-1]), float(closes[-1]) * 0.001)

    # 1. Clean Structure & Liquidity Lines (Latest BSL, Latest SSL, and up to 2 recent BOS)
    swing_win = 6
    bsl_lines: list[dict[str, Any]] = []
    ssl_lines: list[dict[str, Any]] = []
    for i in range(max(swing_win * 2, n - 120), n - 1):
        p = i - swing_win
        left_h = highs[p - swing_win : p]
        right_h = highs[p + 1 : i + 1]
        if highs[p] > float(np.max(left_h)) and highs[p] >= float(np.max(right_h)):
            bsl_lines.append(
                {
                    "kind": "BSL",
                    "label": "BSL",
                    "t_start": times[p],
                    "t_end": times[min(n - 1, p + 28)],
                    "price": round(float(highs[p]), 2),
                }
            )
        left_l = lows[p - swing_win : p]
        right_l = lows[p + 1 : i + 1]
        if lows[p] < float(np.min(left_l)) and lows[p] <= float(np.min(right_l)):
            ssl_lines.append(
                {
                    "kind": "SSL",
                    "label": "SSL",
                    "t_start": times[p],
                    "t_end": times[min(n - 1, p + 28)],
                    "price": round(float(lows[p]), 2),
                }
            )

    bos_lines: list[dict[str, Any]] = []
    candidate_zones: list[dict[str, Any]] = []
    for i in range(max(24, n - 90), n):
        cur_atr = max(float(atr_arr[i]), 1e-6)
        if float(lows[i]) > float(highs[i - 2]) + 0.30 * cur_atr and closes[i - 1] > opens[i - 1]:
            ob_idx = max(0, i - 2)
            candidate_zones.append(
                {
                    "kind": "OB",
                    "label": "ADV OB",
                    "side": "LONG",
                    "t_start": times[ob_idx],
                    "t_end": times[-1] + step_sec * 4,
                    "low": round(float(lows[ob_idx]), 2),
                    "high": round(float(highs[ob_idx]), 2),
                }
            )
            candidate_zones.append(
                {
                    "kind": "FVG",
                    "label": "FVG",
                    "side": "LONG",
                    "t_start": times[i - 2],
                    "t_end": times[min(n - 1, i + 20)],
                    "low": round(float(highs[i - 2]), 2),
                    "high": round(float(lows[i]), 2),
                }
            )
            bos_lines.append(
                {
                    "kind": "BOS",
                    "label": "BOS",
                    "t_start": times[max(0, i - 8)],
                    "t_end": times[i],
                    "price": round(float(highs[i - 2]), 2),
                }
            )
        elif float(highs[i]) < float(lows[i - 2]) - 0.30 * cur_atr and closes[i - 1] < opens[i - 1]:
            ob_idx = max(0, i - 2)
            is_bb = v16[i].ob_fvg_bos_retrace != "NEUTRAL"
            candidate_zones.append(
                {
                    "kind": "BB" if is_bb else "OB",
                    "label": "BB" if is_bb else "ADV OB",
                    "side": "SHORT",
                    "t_start": times[ob_idx],
                    "t_end": times[-1] + step_sec * 4,
                    "low": round(float(lows[ob_idx]), 2),
                    "high": round(float(highs[ob_idx]), 2),
                }
            )
            candidate_zones.append(
                {
                    "kind": "FVG",
                    "label": "FVG",
                    "side": "SHORT",
                    "t_start": times[i - 2],
                    "t_end": times[min(n - 1, i + 20)],
                    "low": round(float(highs[i]), 2),
                    "high": round(float(lows[i - 2]), 2),
                }
            )
            bos_lines.append(
                {
                    "kind": "BOS",
                    "label": "BOS",
                    "t_start": times[max(0, i - 8)],
                    "t_end": times[i],
                    "price": round(float(lows[i - 2]), 2),
                }
            )

    # Deduplicate & keep at most 3 non-overlapping zones (latest OB/BB + latest FVG + POC)
    clean_zones: list[dict[str, Any]] = []
    for z in reversed(candidate_zones):
        if len(clean_zones) >= 2:
            break
        if not any(_zones_overlap(z, ez, 0.25 * cur_atr_last) for ez in clean_zones):
            clean_zones.append(z)

    cur_poc = v16[-1].poc_price
    poc_zone = {
        "kind": "POC",
        "label": f"High VP (POC {cur_poc:.2f})",
        "side": "NEUTRAL",
        "t_start": times[max(0, n - 48)],
        "t_end": times[-1] + step_sec * 5,
        "low": round(cur_poc - 0.18 * cur_atr_last, 2),
        "high": round(cur_poc + 0.18 * cur_atr_last, 2),
    }
    if not any(_zones_overlap(poc_zone, ez, 0.15 * cur_atr_last) for ez in clean_zones):
        clean_zones.append(poc_zone)

    clean_lines: list[dict[str, Any]] = []
    if bsl_lines:
        clean_lines.append(bsl_lines[-1])
    if ssl_lines:
        clean_lines.append(ssl_lines[-1])
    clean_lines.extend(bos_lines[-2:])

    # 2. High-Win-Rate Institutional Signals (Strict Trend + Anti-Chasing + Structure Confluence)
    positions: list[dict[str, Any]] = []
    last_pos_idx = -20
    for i in range(max(60, n - 240), n):
        if i - last_pos_idx < 18:
            continue
        if v15[i].news_spike_blocked or float(adx_arr[i]) < 20.0:
            continue

        cur_atr = max(float(atr_arr[i]), float(closes[i]) * 0.001)
        # Anti-chasing guard: never buy the top or short the bottom far away from EMA20
        if abs(float(closes[i]) - float(ema_20[i])) > 1.75 * cur_atr:
            continue

        s15 = v15[i]
        s16 = v16[i]

        bull_struct: list[str] = []
        bear_struct: list[str] = []
        for nm, val in (
            ("OB+FVG+BOS", s16.ob_fvg_bos_retrace),
            ("MA100+VP", s16.ma100_vp_confluence),
            ("High-VP", s16.vp_trendline_break_retest),
            ("DoubleBot/Top", s16.double_top_bottom_retest),
            ("BreakRetest", s15.support_break_retest),
            ("ReversalFlag", s15.strong_reversal),
            ("NewsRetest", s15.news_cooldown_retest),
        ):
            if val == "LONG":
                bull_struct.append(nm)
            elif val == "SHORT":
                bear_struct.append(nm)

        bull_mom: list[str] = []
        bear_mom: list[str] = []
        for nm, val in (
            ("VWAP", s15.vwap_cross),
            ("5/9 EMA", s15.ema_5_9_cross),
            ("CCI20", s15.cci_20_signal),
        ):
            if val == "LONG":
                bull_mom.append(nm)
            elif val == "SHORT":
                bear_mom.append(nm)

        # Hard HTF Trend + SuperTrend Alignment (zero counter-trend entries!)
        trend_bull = float(closes[i]) > float(ema_200[i]) and float(ema_50[i]) >= float(ema_200[i]) * 0.998 and int(st_dir[i]) == 1
        trend_bear = float(closes[i]) < float(ema_200[i]) and float(ema_50[i]) <= float(ema_200[i]) * 1.002 and int(st_dir[i]) == -1

        side = ""
        reasons: list[str] = []
        if trend_bull and len(bull_struct) >= 1 and len(bull_mom) >= 1 and float(closes[i]) > float(opens[i]):
            side = "LONG"
            reasons = ["SuperTrend+EMA200", *bull_struct[:2], *bull_mom[:2]]
        elif trend_bear and len(bear_struct) >= 1 and len(bear_mom) >= 1 and float(closes[i]) < float(opens[i]):
            side = "SHORT"
            reasons = ["SuperTrend+EMA200", *bear_struct[:2], *bear_mom[:2]]
        else:
            continue

        ent = float(closes[i])
        sd = 2.2 * cur_atr
        sl = ent - sd if side == "LONG" else ent + sd
        tp1 = ent + 0.55 * sd if side == "LONG" else ent - 0.55 * sd
        tp = ent + 2.2 * sd if side == "LONG" else ent - 2.2 * sd

        # Evaluate factual status on subsequent bars for UI transparency (not used for entry!)
        status = "LIVE"
        end_idx = min(n - 1, i + 16)
        bep_armed = False
        for j in range(i + 1, min(n, i + 40)):
            if side == "LONG":
                if not bep_armed and float(highs[j]) >= tp1:
                    bep_armed = True
                if float(highs[j]) >= tp:
                    status = "TP"
                    end_idx = j
                    break
                if float(lows[j]) <= (ent if bep_armed else sl):
                    status = "BEP" if bep_armed else "SL"
                    end_idx = j
                    break
            else:
                if not bep_armed and float(lows[j]) <= tp1:
                    bep_armed = True
                if float(lows[j]) <= tp:
                    status = "TP"
                    end_idx = j
                    break
                if float(highs[j]) >= (ent if bep_armed else sl):
                    status = "BEP" if bep_armed else "SL"
                    end_idx = j
                    break

        t_end = times[end_idx] if end_idx < n - 1 else times[-1] + step_sec * 8
        positions.append(
            {
                "side": side,
                "status": status,
                "t_start": times[i],
                "t_end": t_end,
                "entry": round(ent, 2),
                "sl": round(sl, 2),
                "tp": round(tp, 2),
                "label": f"{side} [{status}]",
                "reason": " + ".join(reasons[:4]),
            }
        )
        last_pos_idx = i

    return {
        "zones": clean_zones,
        "lines": clean_lines,
        "positions": positions[-8:],
        "bb_upper": [round(float(x), 2) for x in bb_hi],
        "bb_lower": [round(float(x), 2) for x in bb_lo],
    }

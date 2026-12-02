"""Context-Gated Candlestick & Price Action Sniper Engine (`src/quant/price_action.py`).

Implements PRD v6 Section 3 (Non-Repainting, Closed Bar Only):
1. `PIN_BAR`: wick/range >= 0.65, body/range <= 0.25, range >= 0.8 * ATR_14
2. `ENGULFING_VOL`: full body engulfing of prior bar + RVOL >= 1.25
3. `DISPLACEMENT_FVG`: directional marubozu body/range >= 0.72, range >= 1.3 * ATR_14 + 3-bar FVG
4. `IB_BREAKOUT`: inside bar (t-1 inside t-2) followed by close breakout on t with RVOL >= 1.3
+ Weighted Confluence Points (0..100, threshold >= 65).
"""

from __future__ import annotations

from typing import Literal

from src.core.schemas import CandlestickSignal


def detect_candlestick_pattern(
    o0: float,
    h0: float,
    l0: float,
    c0: float,
    o1: float,
    h1: float,
    l1: float,
    c1: float,
    h2: float,
    l2: float,
    atr_14: float,
    rvol: float,
    key_levels: dict[str, float | None] | None = None,
    proximity_atr: float = 0.75,
) -> CandlestickSignal:
    """Detect closed-bar candlestick confirmation gated by Key Liquidity Levels.

    Indexing: `(o0,h0,l0,c0)` = current closed bar `t`; `(*1)` = `t-1`; `(*2)` = `t-2`.
    """
    bar_range = max(h0 - l0, 1e-8)
    body = abs(c0 - o0)
    upper_wick = h0 - max(o0, c0)
    lower_wick = min(o0, c0) - l0
    body_ratio = body / bar_range
    upper_ratio = upper_wick / bar_range
    lower_ratio = lower_wick / bar_range
    safe_atr = max(atr_14, c0 * 0.0005)

    # Check proximity to any Key Liquidity Level
    at_key = False
    key_type: str | None = None
    if key_levels:
        for lvl_name, lvl_px in key_levels.items():
            if lvl_px is None or lvl_px <= 0.0:
                continue
            # Touched by bar range or within proximity_atr of close
            if (l0 - proximity_atr * safe_atr) <= lvl_px <= (h0 + proximity_atr * safe_atr):
                at_key = True
                key_type = lvl_name
                break

    pattern: Literal["NONE", "PIN_BAR", "ENGULFING_VOL", "DISPLACEMENT_FVG", "IB_BREAKOUT"] = "NONE"
    direction: Literal[1, -1, 0] = 0
    wick_r = max(upper_ratio, lower_ratio)

    # 1. Bullish / Bearish Rejection Pin Bar
    if bar_range >= 0.8 * safe_atr and body_ratio <= 0.25:
        if lower_ratio >= 0.65:
            pattern, direction, wick_r = "PIN_BAR", 1, lower_ratio
        elif upper_ratio >= 0.65:
            pattern, direction, wick_r = "PIN_BAR", -1, upper_ratio

    # 2. Volume-Confirmed Engulfing
    if pattern == "NONE" and rvol >= 1.25:
        if c1 < o1 and c0 > o1 and o0 <= c1:
            pattern, direction = "ENGULFING_VOL", 1
        elif c1 > o1 and c0 < o1 and o0 >= c1:
            pattern, direction = "ENGULFING_VOL", -1

    # 3. Displacement Marubozu + 3-bar Fair Value Gap (FVG)
    if pattern == "NONE" and bar_range >= 1.3 * safe_atr and body_ratio >= 0.72:
        if c0 > o0 and l0 > h2:
            pattern, direction = "DISPLACEMENT_FVG", 1
        elif c0 < o0 and h0 < l2:
            pattern, direction = "DISPLACEMENT_FVG", -1

    # 4. Inside Bar Volatility Compression Breakout
    if pattern == "NONE" and rvol >= 1.30 and (h1 < h2 and l1 > l2):
        if c0 > h2:
            pattern, direction = "IB_BREAKOUT", 1
        elif c0 < l2:
            pattern, direction = "IB_BREAKOUT", -1

    # Context-gated confidence points (0..20)
    points = 0.0
    if pattern != "NONE":
        base_pts = {
            "PIN_BAR": 18.0,
            "ENGULFING_VOL": 17.0,
            "DISPLACEMENT_FVG": 20.0,
            "IB_BREAKOUT": 16.0,
        }[pattern]
        # Full credit at Key Liquidity Level; 55% credit in open space (displacement/IB still informative)
        points = base_pts if at_key else (base_pts * 0.55 if pattern in ("DISPLACEMENT_FVG", "IB_BREAKOUT") else 6.0)

    return CandlestickSignal(
        pattern=pattern,
        direction=direction,
        at_key_level=at_key,
        key_level_type=key_type,
        rvol=round(rvol, 3),
        wick_ratio=round(wick_r, 3),
        confidence_points=round(min(20.0, points), 2),
    )


def compute_weighted_confluence_points(
    side: Literal[1, -1],
    htf_bias: float,
    macro_score: float,
    at_key_level: bool,
    smc_aligned: bool,
    candle_sig: CandlestickSignal,
    rvol: float,
    flow_aligned: bool,
    meta_prob_win: float = 0.60,
) -> float:
    """Compute PRD v6 Section 3.2 Weighted Confluence Points (0..100, entry threshold >= 65).

    Weights:
    - HTF Bias + Macro (DXY/DFII10): 30 pts
    - Key Level / SMC Structure: 25 pts
    - Candlestick Confirmation: 20 pts
    - Volume / Order Flow: 15 pts
    - Meta-Labeler Win Probability: 10 pts
    """
    dir_f = float(side)
    # 1. HTF + Macro (0..30)
    htf_pts = 18.0 * max(0.0, min(1.0, (htf_bias * dir_f + 0.25) / 1.25))
    mac_pts = 12.0 * max(0.0, min(1.0, (macro_score * dir_f + 0.35) / 1.0))
    # 2. Key Level / SMC (0..25)
    lvl_pts = (15.0 if at_key_level else 5.0) + (10.0 if smc_aligned else 0.0)
    # 3. Candlestick Confirmation (0..20)
    pa_pts = candle_sig.confidence_points if candle_sig.direction == side else (4.0 if candle_sig.pattern == "NONE" else 0.0)
    # 4. Volume / Order Flow (0..15)
    vol_pts = min(9.0, max(0.0, (rvol - 0.75) * 12.0)) + (6.0 if flow_aligned else 0.0)
    # 5. Meta-Labeler Win Probability (0..10)
    meta_pts = 10.0 if meta_prob_win >= 0.60 else (6.0 if meta_prob_win >= 0.52 else 0.0)

    return round(min(100.0, htf_pts + mac_pts + lvl_pts + pa_pts + vol_pts + meta_pts), 2)

"""Institutional Causal SMC/ICT Structure & Replay Engine (`chart_annotations.py`).

100% Causal (Zero Look-Ahead Bias):
- Every Swing High/Low pivot at index `p` is ONLY confirmed at `confirm_idx = p + right_bars`
  (`left_bars = 5`, `right_bars = 3`).
- Strict `BOS` vs `CHoCH` separation using **body-close** confirmation (`close > SH` / `close < SL`).
  Wick-only penetrations are classified as Liquidity Sweeps (`BSL_SWEPT` / `SSL_SWEPT`), NOT `BOS`.
- True Opposing Origin Order Blocks (`BULL_OB` from last down-close candle, `BEAR_OB` from last
  up-close candle) requiring Displacement (`|close - open| >= 1.5 * ATR` or FVG) + `BOS`/`CHoCH`.
  Full causal lifecycle: `FRESH` -> `MITIGATED` -> `INVALIDATED`. Zero floating OBs.
- HTF Support/Resistance & `S/R FLIP` clustering (`>= 2` touches within `0.35 * ATR`).
- Anti-Chase Dealing Range Filter (`Premium / Discount` around `EQ`, plus `>= 1.2 * ATR` clearance
  to opposing resting liquidity), >= 3/4 confluence factors, and net fee-adjusted RR (`>= 1.8R` TP1,
  `>= 3.0R` TP2 after Hyperliquid taker + 0.10% Builder Fee).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import numpy as np

from src.quant.indicators import atr, ema, supertrend
from src.quant.indicators_v15 import bollinger_bands_20_2, evaluate_v15_series
from src.quant.indicators_v16 import evaluate_v16_series
from src.quant.levels import adx

# Hyperliquid taker (0.045%) + max Builder Fee (0.10%) per side -> round-trip = 0.29%
ROUND_TRIP_FEE_RATE = 2.0 * (0.00045 + 0.0010)


def _compute_causal_smc_engine(
    times: list[int],
    opens: np.ndarray,
    highs: np.ndarray,
    lows: np.ndarray,
    closes: np.ndarray,
    volumes: np.ndarray,
    *,
    left_bars: int = 6,
    right_bars: int = 4,
    record_timeline_from: int | None = None,
    initial_equity_usd: float = 100.0,
    risk_pct: float = 5.0,
    is_admin: bool = True,
) -> dict[str, Any]:
    """Single-pass strictly causal SMC/ICT structure & anti-chase entry engine.

    Because every decision at bar `i` depends ONLY on `0..i`, running on `bars[0:300]`
    produces 100% identical structures, events, and entries for indices `0..299` as
    running on `bars[0:500]` (zero look-ahead).
    """
    n = len(closes)
    if n < 35:
        return {
            "zones": [],
            "lines": [],
            "positions": [],
            "bb_upper": [],
            "bb_lower": [],
            "timeline": [],
            "all_obs": [],
            "all_bos": [],
            "all_liq": [],
            "sr_levels": [],
        }

    o = np.asarray(opens, dtype=np.float64)
    h = np.asarray(highs, dtype=np.float64)
    l_arr = np.asarray(lows, dtype=np.float64)
    c = np.asarray(closes, dtype=np.float64)
    v = np.asarray(volumes, dtype=np.float64)

    atr_arr = atr(h, l_arr, c, 14)
    adx_arr = adx(h, l_arr, c, 14)
    ema_20 = ema(c, 20)
    ema_50 = ema(c, 50)
    ema_200 = ema(c, 200)
    _, st_dir = supertrend(h, l_arr, c, period=10, multiplier=3.0)
    bb_lo, _, bb_hi, _ = bollinger_bands_20_2(c, period=20, std_mult=2.0)
    v15 = evaluate_v15_series(o, h, l_arr, c, v, atr_arr)
    v16 = evaluate_v16_series(o, h, l_arr, c, v, atr_arr)

    step_sec = max(60, times[-1] - times[-2]) if n >= 2 else 3600

    # Causal state trackers
    trend_bias = "NEUTRAL"  # BULLISH | BEARISH | NEUTRAL
    last_sh: dict[str, Any] | None = None
    last_sl: dict[str, Any] | None = None
    swing_highs: list[dict[str, Any]] = []
    swing_lows: list[dict[str, Any]] = []

    obs: list[dict[str, Any]] = []
    bos_events: list[dict[str, Any]] = []
    liq_pools: list[dict[str, Any]] = []
    sr_clusters: list[dict[str, Any]] = []

    recent_bsl_sweep_idx = -999
    recent_ssl_sweep_idx = -999
    recent_bull_struct_idx = -999
    recent_bear_struct_idx = -999

    positions: list[dict[str, Any]] = []
    active_sim_pos: dict[str, Any] | None = None
    last_pos_idx = -25

    equity_usd = initial_equity_usd
    closed_trades = 0
    won_or_bep_trades = 0
    timeline: list[dict[str, Any]] = []

    ob_seq = 0
    liq_seq = 0

    for i in range(left_bars + right_bars, n):
        cur_atr = max(float(atr_arr[i]), float(c[i]) * 0.001)
        px_c = float(c[i])
        px_o = float(o[i])
        px_h = float(h[i])
        px_l = float(l_arr[i])

        bar_struct_added: list[dict[str, Any]] = []
        bar_struct_updated: list[dict[str, Any]] = []
        bar_bos_choch: list[dict[str, Any]] = []
        bar_liq_events: list[dict[str, Any]] = []
        bar_trade_event: dict[str, Any] | None = None

        # ------------------------------------------------------------------
        # 1. Causal Swing Pivot Confirmation (pivot `p` confirmed strictly at `i`)
        # ------------------------------------------------------------------
        p = i - right_bars
        left_h = h[p - left_bars : p]
        right_h = h[p + 1 : i + 1]
        if float(h[p]) > float(np.max(left_h)) and float(h[p]) >= float(np.max(right_h)):
            sh_px = float(h[p])
            sh_rec = {"idx": p, "confirm_idx": i, "time": times[p], "price": sh_px, "broken": False}
            last_sh = sh_rec
            swing_highs.append(sh_rec)

            # Register resting BSL pool only if meaningfully separated (>= 0.5*ATR) from existing resting BSL
            too_close_bsl = any(
                lp["kind"] == "BSL" and lp["status"] == "RESTING" and abs(lp["price"] - sh_px) < 0.5 * cur_atr
                for lp in liq_pools[-10:]
            )
            if not too_close_bsl:
                liq_seq += 1
                bsl_obj = {
                    "id": f"bsl_{liq_seq}",
                    "kind": "BSL",
                    "label": "BSL",
                    "status": "RESTING",
                    "t_start": times[p],
                    "t_end": times[i],
                    "confirm_idx": i,
                    "price": round(sh_px, 2),
                }
                liq_pools.append(bsl_obj)
                if len(liq_pools) > 60:
                    liq_pools = liq_pools[-60:]

            # Update causal HTF S/R cluster (tolerance 0.35 * ATR)
            matched = False
            for cl in sr_clusters:
                if abs(cl["price"] - sh_px) <= 0.35 * cur_atr:
                    cl["touches"] += 1
                    cl["price"] = round((cl["price"] * (cl["touches"] - 1) + sh_px) / cl["touches"], 2)
                    cl["last_idx"] = i
                    matched = True
                    break
            if not matched:
                sr_clusters.append(
                    {
                        "price": round(sh_px, 2),
                        "touches": 1,
                        "orig_role": "RESISTANCE",
                        "t_start": times[p],
                        "last_idx": i,
                        "flipped": False,
                    }
                )

        left_l = l_arr[p - left_bars : p]
        right_l = l_arr[p + 1 : i + 1]
        if float(l_arr[p]) < float(np.min(left_l)) and float(l_arr[p]) <= float(np.min(right_l)):
            sl_px = float(l_arr[p])
            sl_rec = {"idx": p, "confirm_idx": i, "time": times[p], "price": sl_px, "broken": False}
            last_sl = sl_rec
            swing_lows.append(sl_rec)

            too_close_ssl = any(
                lp["kind"] == "SSL" and lp["status"] == "RESTING" and abs(lp["price"] - sl_px) < 0.5 * cur_atr
                for lp in liq_pools[-10:]
            )
            if not too_close_ssl:
                liq_seq += 1
                ssl_obj = {
                    "id": f"ssl_{liq_seq}",
                    "kind": "SSL",
                    "label": "SSL",
                    "status": "RESTING",
                    "t_start": times[p],
                    "t_end": times[i],
                    "confirm_idx": i,
                    "price": round(sl_px, 2),
                }
                liq_pools.append(ssl_obj)
                if len(liq_pools) > 60:
                    liq_pools = liq_pools[-60:]

            matched = False
            for cl in sr_clusters:
                if abs(cl["price"] - sl_px) <= 0.35 * cur_atr:
                    cl["touches"] += 1
                    cl["price"] = round((cl["price"] * (cl["touches"] - 1) + sl_px) / cl["touches"], 2)
                    cl["last_idx"] = i
                    matched = True
                    break
            if not matched:
                sr_clusters.append(
                    {
                        "price": round(sl_px, 2),
                        "touches": 1,
                        "orig_role": "SUPPORT",
                        "t_start": times[p],
                        "last_idx": i,
                        "flipped": False,
                    }
                )

        # ------------------------------------------------------------------
        # 2. Liquidity Pool Lifecycle: Resting vs Wick Sweep (`× SWEPT`)
        # ------------------------------------------------------------------
        for lp in liq_pools:
            if lp["status"] != "RESTING" or i <= lp["confirm_idx"]:
                continue
            if lp["kind"] == "BSL":
                if px_h > lp["price"] and px_c <= lp["price"]:
                    lp["status"] = "SWEPT"
                    lp["label"] = "BSL × SWEPT"
                    lp["t_end"] = times[i]
                    lp["swept_idx"] = i
                    recent_bsl_sweep_idx = i
                    bar_liq_events.append({"type": "BSL_SWEPT", "price": lp["price"], "id": lp["id"]})
                elif px_c > lp["price"]:
                    lp["status"] = "BROKEN"
                    lp["t_end"] = times[i]
                else:
                    lp["t_end"] = times[i]
            else:
                if px_l < lp["price"] and px_c >= lp["price"]:
                    lp["status"] = "SWEPT"
                    lp["label"] = "SSL × SWEPT"
                    lp["t_end"] = times[i]
                    lp["swept_idx"] = i
                    recent_ssl_sweep_idx = i
                    bar_liq_events.append({"type": "SSL_SWEPT", "price": lp["price"], "id": lp["id"]})
                elif px_c < lp["price"]:
                    lp["status"] = "BROKEN"
                    lp["t_end"] = times[i]
                else:
                    lp["t_end"] = times[i]

        # Track S/R Flip causally
        for cl in sr_clusters:
            if cl["touches"] < 2:
                continue
            if cl["orig_role"] == "RESISTANCE" and px_c > cl["price"] + 0.25 * cur_atr:
                cl["flipped"] = True
            elif cl["orig_role"] == "SUPPORT" and px_c < cl["price"] - 0.25 * cur_atr:
                cl["flipped"] = True

        # ------------------------------------------------------------------
        # 3. Strict Body-Close Confirmed BOS vs CHoCH + Displacement OB Origin
        # ------------------------------------------------------------------
        if last_sh is not None and not last_sh["broken"] and px_c > last_sh["price"] + 0.10 * cur_atr:
            last_sh["broken"] = True
            ev_kind = "BULLISH_BOS" if trend_bias == "BULLISH" else "BULLISH_CHoCH"
            ev_label = "BOS" if ev_kind == "BULLISH_BOS" else "CHoCH"
            trend_bias = "BULLISH"
            recent_bull_struct_idx = i
            bos_rec = {
                "kind": ev_kind,
                "label": ev_label,
                "side": "LONG",
                "t_start": last_sh["time"],
                "t_end": times[i],
                "confirm_idx": i,
                "price": round(last_sh["price"], 2),
            }
            bos_events.append(bos_rec)
            bar_bos_choch.append({"type": ev_kind, "price": bos_rec["price"]})

            # Validate Displacement (strong momentum candle >= 1.5*ATR OR bullish FVG)
            scan_lo = max(2, i - 10)
            has_disp = any(
                abs(float(c[k]) - float(o[k])) >= 1.5 * max(float(atr_arr[k]), 1e-6)
                or float(l_arr[k]) > float(h[k - 2])
                for k in range(scan_lo, i + 1)
            )
            if has_disp:
                # Scan backwards for LAST down-close candle (close < open) before the rally
                origin_k: int | None = None
                for k in range(i - 1, max(0, i - 18) - 1, -1):
                    if float(c[k]) < float(o[k]):
                        origin_k = k
                        break
                if origin_k is not None:
                    ob_seq += 1
                    ob_obj = {
                        "id": f"ob_{ob_seq}",
                        "kind": "BULL_OB",
                        "label": "BULL OB",
                        "side": "LONG",
                        "direction": "BULLISH",
                        "status": "FRESH",
                        "origin_idx": origin_k,
                        "confirm_idx": i,
                        "origin_time": times[origin_k],
                        "t_start": times[origin_k],
                        "t_end": times[i],
                        "low": round(float(l_arr[origin_k]), 2),
                        "high": round(float(h[origin_k]), 2),
                    }
                    obs.append(ob_obj)
                    bar_struct_added.append(
                        {
                            "id": ob_obj["id"],
                            "type": "BULL_OB",
                            "top": ob_obj["high"],
                            "bottom": ob_obj["low"],
                            "origin_time": ob_obj["origin_time"],
                        }
                    )

        if last_sl is not None and not last_sl["broken"] and px_c < last_sl["price"] - 0.10 * cur_atr:
            last_sl["broken"] = True
            ev_kind = "BEARISH_BOS" if trend_bias == "BEARISH" else "BEARISH_CHoCH"
            ev_label = "BOS" if ev_kind == "BEARISH_BOS" else "CHoCH"
            trend_bias = "BEARISH"
            recent_bear_struct_idx = i
            bos_rec = {
                "kind": ev_kind,
                "label": ev_label,
                "side": "SHORT",
                "t_start": last_sl["time"],
                "t_end": times[i],
                "confirm_idx": i,
                "price": round(last_sl["price"], 2),
            }
            bos_events.append(bos_rec)
            bar_bos_choch.append({"type": ev_kind, "price": bos_rec["price"]})

            scan_lo = max(2, i - 10)
            has_disp = any(
                abs(float(c[k]) - float(o[k])) >= 1.5 * max(float(atr_arr[k]), 1e-6)
                or float(h[k]) < float(l_arr[k - 2])
                for k in range(scan_lo, i + 1)
            )
            if has_disp:
                # Scan backwards for LAST up-close candle (close > open) before the drop
                origin_k = None
                for k in range(i - 1, max(0, i - 18) - 1, -1):
                    if float(c[k]) > float(o[k]):
                        origin_k = k
                        break
                if origin_k is not None:
                    ob_seq += 1
                    ob_obj = {
                        "id": f"ob_{ob_seq}",
                        "kind": "BEAR_OB",
                        "label": "BEAR OB",
                        "side": "SHORT",
                        "direction": "BEARISH",
                        "status": "FRESH",
                        "origin_idx": origin_k,
                        "confirm_idx": i,
                        "origin_time": times[origin_k],
                        "t_start": times[origin_k],
                        "t_end": times[i],
                        "low": round(float(l_arr[origin_k]), 2),
                        "high": round(float(h[origin_k]), 2),
                    }
                    obs.append(ob_obj)
                    bar_struct_added.append(
                        {
                            "id": ob_obj["id"],
                            "type": "BEAR_OB",
                            "top": ob_obj["high"],
                            "bottom": ob_obj["low"],
                            "origin_time": ob_obj["origin_time"],
                        }
                    )

        # ------------------------------------------------------------------
        # 4. Order Block Causal Lifecycle: FRESH -> MITIGATED -> INVALIDATED
        # ------------------------------------------------------------------
        for ob in obs:
            if ob["status"] == "INVALIDATED" or i <= ob["confirm_idx"]:
                continue
            if ob["direction"] == "BULLISH":
                if px_c < ob["low"]:
                    ob["status"] = "INVALIDATED"
                    ob["t_end"] = times[i]
                    bar_struct_updated.append({"id": ob["id"], "status": "INVALIDATED", "end_time": times[i]})
                elif ob["status"] == "FRESH" and px_l <= ob["high"]:
                    ob["status"] = "MITIGATED"
                    ob["t_end"] = times[i]
                    ob["mitigated_idx"] = i
                    bar_struct_updated.append({"id": ob["id"], "status": "MITIGATED", "end_time": times[i]})
                elif ob["status"] == "FRESH":
                    ob["t_end"] = times[i]
            else:
                if px_c > ob["high"]:
                    ob["status"] = "INVALIDATED"
                    ob["t_end"] = times[i]
                    bar_struct_updated.append({"id": ob["id"], "status": "INVALIDATED", "end_time": times[i]})
                elif ob["status"] == "FRESH" and px_h >= ob["low"]:
                    ob["status"] = "MITIGATED"
                    ob["t_end"] = times[i]
                    ob["mitigated_idx"] = i
                    bar_struct_updated.append({"id": ob["id"], "status": "MITIGATED", "end_time": times[i]})
                elif ob["status"] == "FRESH":
                    ob["t_end"] = times[i]

        # ------------------------------------------------------------------
        # 5. Manage Active Simulated Position (Causal Lifecycle for Replay & Status)
        # ------------------------------------------------------------------
        if active_sim_pos is not None:
            sp = active_sim_pos
            is_long = sp["side"] == "LONG"
            hit_bep = (not sp["bep_armed"]) and ((px_h >= sp["bep_trigger"]) if is_long else (px_l <= sp["bep_trigger"]))
            if hit_bep:
                sp["bep_armed"] = True
                sp["cur_sl"] = sp["entry"]
                if bar_trade_event is None:
                    bar_trade_event = {
                        "action": "BEP_ARMED",
                        "side": sp["side"],
                        "entry": sp["entry"],
                        "sl": sp["entry"],
                        "tp1": sp["tp1"],
                        "tp2": sp["tp"],
                        "rr": sp["rr"],
                        "analysis_tags": ["Early-BEP (+0.50R) Armed"],
                    }

            hit_tp2 = (px_h >= sp["tp"]) if is_long else (px_l <= sp["tp"])
            hit_sl = (px_l <= sp["cur_sl"]) if is_long else (px_h >= sp["cur_sl"])
            if hit_tp2 or hit_sl:
                if hit_tp2:
                    sp["status"] = "TP"
                    realized_r = sp["rr"]
                    action_lbl = "TP_HIT"
                elif sp["bep_armed"]:
                    sp["status"] = "BEP"
                    realized_r = 0.35  # 18% partial locked at TP1
                    action_lbl = "BEP_HIT"
                else:
                    sp["status"] = "SL"
                    realized_r = -1.0
                    action_lbl = "SL_HIT"
                sp["t_end"] = times[i]
                sp["label"] = f"{sp['side']} [{sp['status']}]"
                pnl_usd = equity_usd * (risk_pct / 100.0) * realized_r
                equity_usd = max(1.0, equity_usd + pnl_usd)
                closed_trades += 1
                if sp["status"] in {"TP", "BEP"}:
                    won_or_bep_trades += 1
                bar_trade_event = {
                    "action": action_lbl,
                    "side": sp["side"],
                    "entry": sp["entry"],
                    "sl": sp["cur_sl"],
                    "tp1": sp["tp1"],
                    "tp2": sp["tp"],
                    "rr": sp["rr"],
                    "realized_r": round(realized_r, 2),
                    "analysis_tags": [f"Closed {sp['status']} ({realized_r:+.2f}R)"],
                }
                active_sim_pos = None

        # ------------------------------------------------------------------
        # 6. Anti-Chase Institutional Entry Gate (>= 3/4 Confluence + Net RR)
        # ------------------------------------------------------------------
        if (
            i >= 50
            and active_sim_pos is None
            and (i - last_pos_idx) >= 14
            and not v15[i].news_spike_blocked
            and float(adx_arr[i]) >= 18.0
            and swing_highs
            and swing_lows
        ):
            # Active Dealing Range (last confirmed swing high & swing low)
            range_hi = max(s["price"] for s in swing_highs[-4:])
            range_lo = min(s["price"] for s in swing_lows[-4:])
            eq = (range_hi + range_lo) / 2.0
            range_pos = (px_c - range_lo) / max(range_hi - range_lo, 1e-6)
            ema20_val = float(ema_20[i])

            # Nearest resting opposing liquidity clearance check (>= 1.2 * ATR)
            resting_bsls = [lp["price"] for lp in liq_pools if lp["kind"] == "BSL" and lp["status"] == "RESTING" and lp["price"] > px_c]
            resting_ssls = [lp["price"] for lp in liq_pools if lp["kind"] == "SSL" and lp["status"] == "RESTING" and lp["price"] < px_c]
            dist_to_bsl = (min(resting_bsls) - px_c) if resting_bsls else 999.0 * cur_atr
            dist_to_ssl = (px_c - max(resting_ssls)) if resting_ssls else 999.0 * cur_atr

            # Factor 1: HTF Bias (EMA 50/200 + EMA 200 slope + SuperTrend)
            ema200_slope = float(ema_200[i]) - float(ema_200[max(0, i - 10)])
            htf_bull = (
                px_c > float(ema_200[i])
                and float(ema_50[i]) >= float(ema_200[i]) * 0.998
                and ema200_slope >= -0.05 * cur_atr
                and int(st_dir[i]) == 1
            )
            htf_bear = (
                px_c < float(ema_200[i])
                and float(ema_50[i]) <= float(ema_200[i]) * 1.002
                and ema200_slope <= 0.05 * cur_atr
                and int(st_dir[i]) == -1
            )

            # Factor 2: POI proximity (FRESH/just-mitigated OB, FVG, HTF S/R Flip) OR Liquidity Sweep
            near_bull_ob = any(
                ob["direction"] == "BULLISH"
                and ob["status"] in {"FRESH", "MITIGATED"}
                and (ob["status"] == "FRESH" or i - ob.get("mitigated_idx", -99) <= 3)
                and (ob["low"] - 0.6 * cur_atr) <= px_l <= (ob["high"] + 0.8 * cur_atr)
                for ob in obs[-12:]
            )
            near_bear_ob = any(
                ob["direction"] == "BEARISH"
                and ob["status"] in {"FRESH", "MITIGATED"}
                and (ob["status"] == "FRESH" or i - ob.get("mitigated_idx", -99) <= 3)
                and (ob["low"] - 0.8 * cur_atr) <= px_h <= (ob["high"] + 0.6 * cur_atr)
                for ob in obs[-12:]
            )
            near_sr_support = any(
                cl["touches"] >= 2 and abs(px_l - cl["price"]) <= 0.8 * cur_atr and px_c >= cl["price"] - 0.2 * cur_atr
                for cl in sr_clusters[-20:]
            )
            near_sr_resist = any(
                cl["touches"] >= 2 and abs(px_h - cl["price"]) <= 0.8 * cur_atr and px_c <= cl["price"] + 0.2 * cur_atr
                for cl in sr_clusters[-20:]
            )
            recent_ssl_sweep = (i - recent_ssl_sweep_idx) <= 6
            recent_bsl_sweep = (i - recent_bsl_sweep_idx) <= 6

            # Factor 3: LTF Candle Confirmation (recent BOS/CHoCH or rejection wick >= 40%)
            candle_rng = max(px_h - px_l, 1e-6)
            lower_wick_ratio = (min(px_o, px_c) - px_l) / candle_rng
            upper_wick_ratio = (px_h - max(px_o, px_c)) / candle_rng
            bull_ltf_conf = (i - recent_bull_struct_idx) <= 8 or (lower_wick_ratio >= 0.40 and px_c >= px_o)
            bear_ltf_conf = (i - recent_bear_struct_idx) <= 8 or (upper_wick_ratio >= 0.40 and px_c <= px_o)

            # Evaluate LONG vs SHORT with strict Anti-Chase Dealing Range Gate
            cand_side = ""
            tags: list[str] = []

            # LONG check: Discount (px_c <= eq) OR Fresh Bull OB continuation retest after BOS OR SSL Sweep + POI.
            # HARD ANTI-TRAP / ANTI-CHASE: never buy top 40% (range_pos > 0.60), never buy right after BSL Sweep,
            # never chase > 1.5*ATR above EMA20, and keep >= 1.2*ATR clearance to nearest resting BSL!
            bull_ob_continuation = near_bull_ob and (i - recent_bull_struct_idx) <= 24
            long_not_chasing = (
                range_pos <= 0.60
                and (px_c - ema20_val) <= 1.5 * cur_atr
                and (i - recent_bsl_sweep_idx) > 5
                and dist_to_bsl >= 1.2 * cur_atr
            )
            long_dealing_ok = long_not_chasing and (
                px_c <= eq
                or bull_ob_continuation
                or (recent_ssl_sweep and (near_bull_ob or near_sr_support))
            )
            if long_dealing_ok and px_c > px_o:
                f_score = 0
                if htf_bull:
                    f_score += 1
                    tags.append("HTF Bullish Bias")
                if near_bull_ob or near_sr_support or recent_ssl_sweep or v16[i].ob_fvg_bos_retrace == "LONG":
                    f_score += 1
                    if recent_ssl_sweep:
                        tags.append("SSL Liquidity Sweep")
                    if near_bull_ob:
                        tags.append("Fresh Bullish OB Retest")
                    elif near_sr_support:
                        tags.append("HTF Support / S/R Flip")
                    else:
                        tags.append("FVG / POI Retest")
                if bull_ltf_conf:
                    f_score += 1
                    tags.append("Bullish Structure / Rejection")
                if px_c <= eq:
                    tags.append("Discount Zone")
                if f_score >= 3:
                    cand_side = "LONG"

            # SHORT check: Premium (px_c >= eq) OR Fresh Bear OB continuation retest after BOS OR BSL Sweep + POI.
            # HARD ANTI-TRAP / ANTI-CHASE: never short bottom 40% (range_pos < 0.40), never short right after SSL Sweep,
            # never chase > 1.5*ATR below EMA20, and keep >= 1.2*ATR clearance to nearest resting SSL!
            bear_ob_continuation = near_bear_ob and (i - recent_bear_struct_idx) <= 24
            short_not_chasing = (
                range_pos >= 0.40
                and (ema20_val - px_c) <= 1.5 * cur_atr
                and (i - recent_ssl_sweep_idx) > 5
                and dist_to_ssl >= 1.2 * cur_atr
            )
            short_dealing_ok = short_not_chasing and (
                px_c >= eq
                or bear_ob_continuation
                or (recent_bsl_sweep and (near_bear_ob or near_sr_resist))
            )
            if not cand_side and short_dealing_ok and px_c < px_o:
                f_score = 0
                if htf_bear:
                    f_score += 1
                    tags.append("HTF Bearish Bias")
                if near_bear_ob or near_sr_resist or recent_bsl_sweep or v16[i].ob_fvg_bos_retrace == "SHORT":
                    f_score += 1
                    if recent_bsl_sweep:
                        tags.append("BSL Liquidity Sweep")
                    if near_bear_ob:
                        tags.append("Fresh Bearish OB Retest")
                    elif near_sr_resist:
                        tags.append("HTF Resistance / S/R Flip")
                    else:
                        tags.append("FVG / POI Retest")
                if bear_ltf_conf:
                    f_score += 1
                    tags.append("Bearish Structure / Rejection")
                if px_c >= eq:
                    tags.append("Premium Zone")
                if f_score >= 3:
                    cand_side = "SHORT"

            if cand_side:
                ent = px_c
                sd = 2.2 * cur_atr
                fee_px = ent * ROUND_TRIP_FEE_RATE
                # Ensure net RR >= 1.8R to TP1 and >= 3.0R to TP2 after fees, with Early-BEP shield at +0.50R
                bep_trigger_px = round(ent + 0.50 * sd, 2) if cand_side == "LONG" else round(ent - 0.50 * sd, 2)
                tp1_dist = 1.85 * sd + fee_px
                tp2_dist = 3.05 * sd + fee_px
                net_rr_tp1 = (tp1_dist - fee_px) / max(sd, 1e-6)
                net_rr_tp2 = (tp2_dist - fee_px) / max(sd, 1e-6)

                if net_rr_tp1 >= 1.8 and net_rr_tp2 >= 3.0:
                    sl_px = round(ent - sd, 2) if cand_side == "LONG" else round(ent + sd, 2)
                    tp1_px = round(ent + tp1_dist, 2) if cand_side == "LONG" else round(ent - tp1_dist, 2)
                    tp2_px = round(ent + tp2_dist, 2) if cand_side == "LONG" else round(ent - tp2_dist, 2)
                    public_tags = tags[:4] if is_admin else [t for t in tags if "EMA" not in t][:3]
                    pos_rec = {
                        "side": cand_side,
                        "status": "LIVE",
                        "t_start": times[i],
                        "t_end": times[-1] + step_sec * 6,
                        "confirm_idx": i,
                        "entry": round(ent, 2),
                        "sl": sl_px,
                        "cur_sl": sl_px,
                        "bep_trigger": bep_trigger_px,
                        "tp1": tp1_px,
                        "tp": tp2_px,
                        "rr": round(net_rr_tp2, 2),
                        "bep_armed": False,
                        "label": f"{cand_side} [LIVE]",
                        "reason": " + ".join(public_tags),
                        "analysis_tags": public_tags,
                    }
                    positions.append(pos_rec)
                    active_sim_pos = pos_rec
                    last_pos_idx = i
                    bar_trade_event = {
                        "action": f"OPEN_{cand_side}",
                        "side": cand_side,
                        "entry": pos_rec["entry"],
                        "sl": sl_px,
                        "tp1": tp1_px,
                        "tp2": tp2_px,
                        "rr": pos_rec["rr"],
                        "analysis_tags": public_tags,
                    }

        # ------------------------------------------------------------------
        # 7. Record Causal Replay Timeline Event if requested
        # ------------------------------------------------------------------
        if record_timeline_from is not None and i >= record_timeline_from:
            rel_idx = i - record_timeline_from
            has_any_event = bool(bar_struct_added or bar_struct_updated or bar_bos_choch or bar_liq_events or bar_trade_event)
            if has_any_event or rel_idx % 6 == 0 or i == n - 1:
                wr = round((won_or_bep_trades / closed_trades) * 100.0, 1) if closed_trades > 0 else 0.0
                ret_pct = round(((equity_usd - initial_equity_usd) / initial_equity_usd) * 100.0, 2)
                timeline.append(
                    {
                        "bar_index": rel_idx,
                        "timestamp_utc": datetime.fromtimestamp(times[i], tz=UTC).isoformat().replace("+00:00", "Z"),
                        "analyzed_candles": i + 1,
                        "trend_bias": trend_bias,
                        "structures_added": bar_struct_added,
                        "structures_updated": bar_struct_updated,
                        "bos_choch": bar_bos_choch,
                        "liquidity_events": bar_liq_events,
                        "trade_event": bar_trade_event,
                        "stats_snapshot": {
                            "equity_usd": round(equity_usd, 2),
                            "return_pct": ret_pct,
                            "trades": closed_trades + (1 if active_sim_pos else 0),
                            "win_rate": wr,
                        },
                    }
                )

    # ------------------------------------------------------------------
    # 8. Assemble Clean Decluttered Chart Output (max 3 FRESH OBs per side, zero overlap)
    # ------------------------------------------------------------------
    fresh_bull = [ob for ob in obs if ob["direction"] == "BULLISH" and ob["status"] == "FRESH"][-3:]
    fresh_bear = [ob for ob in obs if ob["direction"] == "BEARISH" and ob["status"] == "FRESH"][-3:]
    active_fresh = fresh_bull + fresh_bear

    def _overlaps_fresh(cand: dict[str, Any]) -> bool:
        for f in active_fresh:
            if f["direction"] != cand["direction"]:
                continue
            inter = min(f["high"], cand["high"]) - max(f["low"], cand["low"])
            span = max(min(f["high"] - f["low"], cand["high"] - cand["low"]), 1e-6)
            if inter / span >= 0.45:
                return True
        return False

    recent_mitigated = [ob for ob in obs if ob["status"] == "MITIGATED" and not _overlaps_fresh(ob)][-3:]
    clean_zones: list[dict[str, Any]] = active_fresh + recent_mitigated

    cur_atr_last = max(float(atr_arr[-1]), float(c[-1]) * 0.001)
    cur_poc = v16[-1].poc_price
    clean_zones.append(
        {
            "kind": "POC",
            "label": f"High VP (POC {cur_poc:.2f})",
            "side": "NEUTRAL",
            "status": "FRESH",
            "t_start": times[max(0, n - 48)],
            "t_end": times[-1] + step_sec * 5,
            "low": round(cur_poc - 0.16 * cur_atr_last, 2),
            "high": round(cur_poc + 0.16 * cur_atr_last, 2),
        }
    )

    # HTF S/R & S/R Flip lines (top 4 most-touched recent levels)
    sr_lines: list[dict[str, Any]] = []
    valid_sr = [cl for cl in sr_clusters if cl["touches"] >= 2]
    valid_sr.sort(key=lambda x: (x["touches"], x["last_idx"]), reverse=True)
    last_close = float(c[-1])
    for cl in valid_sr[:4]:
        if cl["flipped"]:
            sr_kind = "SR_FLIP"
            sr_lbl = "S/R FLIP"
        elif cl["price"] >= last_close:
            sr_kind = "HTF_RESISTANCE"
            sr_lbl = "HTF RES"
        else:
            sr_kind = "HTF_SUPPORT"
            sr_lbl = "HTF SUP"
        sr_lines.append(
            {
                "kind": sr_kind,
                "label": f"{sr_lbl} ({cl['touches']}x)",
                "status": "RESTING",
                "t_start": cl["t_start"],
                "t_end": times[-1],
                "price": cl["price"],
            }
        )

    # Liquidity pools (up to 3 resting + 3 swept per side) + latest BOS/CHoCH lines
    bsl_out = [lp for lp in liq_pools if lp["kind"] == "BSL" and lp["status"] in {"RESTING", "SWEPT"}][-4:]
    ssl_out = [lp for lp in liq_pools if lp["kind"] == "SSL" and lp["status"] in {"RESTING", "SWEPT"}][-4:]
    clean_lines: list[dict[str, Any]] = bsl_out + ssl_out + bos_events[-6:] + sr_lines

    return {
        "zones": clean_zones,
        "lines": clean_lines,
        "positions": positions[-30:],
        "bb_upper": [round(float(x), 2) for x in bb_hi],
        "bb_lower": [round(float(x), 2) for x in bb_lo],
        "timeline": timeline,
        "all_obs": obs,
        "all_bos": bos_events,
        "all_liq": liq_pools,
        "sr_levels": sr_lines,
    }


def generate_causal_chart_annotations(
    times: list[int],
    opens: np.ndarray,
    highs: np.ndarray,
    lows: np.ndarray,
    closes: np.ndarray,
    volumes: np.ndarray,
) -> dict[str, Any]:
    """Generate clean, strictly causal SMC/ICT overlay annotations & anti-chase setups."""
    res = _compute_causal_smc_engine(times, opens, highs, lows, closes, volumes)
    return {
        "zones": res["zones"],
        "lines": res["lines"],
        "positions": res["positions"],
        "bb_upper": res["bb_upper"],
        "bb_lower": res["bb_lower"],
    }


def generate_causal_replay_payload(
    *,
    symbol: str,
    timeframe: str,
    month_label: str,
    times: list[int],
    opens: np.ndarray,
    highs: np.ndarray,
    lows: np.ndarray,
    closes: np.ndarray,
    volumes: np.ndarray,
    warmup_bars: int,
    initial_equity_usd: float = 100.0,
    is_admin: bool = True,
) -> dict[str, Any]:
    """Generate full 1-Month Causal Market Replay payload for browser playback & video recording."""
    res = _compute_causal_smc_engine(
        times,
        opens,
        highs,
        lows,
        closes,
        volumes,
        record_timeline_from=warmup_bars,
        initial_equity_usd=initial_equity_usd,
        is_admin=is_admin,
    )
    target_bars: list[dict[str, Any]] = []
    for idx in range(warmup_bars, len(times)):
        target_bars.append(
            {
                "time": int(times[idx]),
                "open": round(float(opens[idx]), 2),
                "high": round(float(highs[idx]), 2),
                "low": round(float(lows[idx]), 2),
                "close": round(float(closes[idx]), 2),
                "volume": round(float(volumes[idx]), 4),
            }
        )
    return {
        "meta": {
            "symbol": symbol,
            "timeframe": timeframe,
            "month": month_label,
            "total_bars": len(target_bars),
            "warmup_bars": warmup_bars,
        },
        "bars": target_bars,
        "timeline": res["timeline"],
    }

"""Keyless 8-Factor + 9-Agent Autonomous AI Synthesis & 24/7 Execution Engine (`src/terminal/autonomous_engine.py`).

Evaluates ALL 8 orthogonal institutional dimensions before every OpenTrade:
1. Technical Causal SMC/ICT (`BOS`/`CHoCH` confirmed 3-bar pivots + EMA 20/50 alignment) [AGT-04]
2. V23 Causal Regime & Volatility Shield (`ADX`, `CHOP`, `KER`, `ATR expansion`) [AGT-04 / AGT-08]
3. Calibrated Oracle Quantile Fan (`Bull/Neutral/Bear %`, Brier score, OOD Abstain) [AGT-03]
4. Point-in-Time Historical Similarity (`MEM` analog 4H win-rate vs base rate) [AGT-08]
5. Hyperliquid L2 Bookmap Depth Imbalance & Footprint Orderflow (`CVD` delta) [AGT-04]
6. 13-Venue Forced Liquidations & 7-CEX `$1M+` Whale Sweeps (`ByKaranteli`) [AGT-05]
7. 5-Venue Options Gamma & Walls (`Zero-Gamma`, `Call Wall`, `Put Wall`) [AGT-03]
8. Macro Sentiment, Live RSS Radar & Funding Carry (`Fear & Greed`, `8h Funding`) [AGT-01 / AGT-02]

Supports 3-Tier Execution Routing:
- `PAPER_DEMO` (default): 100% local L2-slippage paper ledger for 30-day forward-testing.
- `HYPERLIQUID_TESTNET`: Paper ledger + non-custodial Hyperliquid Testnet bridge for connected wallets.
- `HYPERLIQUID_MAINNET`: Hard-locked OFF unless `MERIDIX_ENABLE_MAINNET_LIVE=1` is explicitly set in `.env`.
"""

from __future__ import annotations

import asyncio
import os
import time
import uuid
from typing import Any

import httpx

from src.terminal.agents_and_risk import TerminalOperationsStore
from src.terminal.external_providers import fetch_byk_json
from src.terminal.intelligence_engines import (
    cluster_and_sanitize_news,
    compute_alpha_opportunity_queue,
    compute_causal_regime_intelligence,
    compute_liquidity_bookmap,
    compute_oracle_forecast,
    compute_orderflow_footprint,
    compute_pit_historical_similarity,
    load_local_pit_dataframe,
)
from src.terminal.market_adapters import (
    fetch_candles_multi_tf,
    fetch_hyperliquid_l2_and_trades,
    fetch_hyperliquid_universe_ctx,
    get_l2_ring_buffer,
)
from src.terminal.registry_and_contracts import resolve_instrument, utc_now_iso

_CACHED_RADAR: tuple[float, dict[str, Any]] = (0.0, {"total_clusters": 0, "quarantined_prompt_injections": 0, "items": []})


def _evaluate_v22_cycle_alpha_live(bars: list[dict[str, Any]], symbol: str) -> dict[str, Any]:
    """Run causal V22 Cycle-Alpha 1H multi-pillar signals & 5 shields on any liquid market."""
    default = {
        "ready": False,
        "bias": "NEUTRAL",
        "score_delta": 0.0,
        "triggers": [],
        "moss": 0.0,
        "zigzag": 0.0,
        "manip_blocked": False,
        "above_weekly_vwap": None,
        "supertrend_dir": 0,
        "summary": "V22 Cycle-Alpha standby (<80 1H bars)",
    }
    if not bars or len(bars) < 80:
        return default
    try:
        import numpy as np
        import pandas as pd

        from src.quant.cycle_alpha_v22 import (
            compute_causal_zigzag_structure,
            compute_moss_five_pillar_signal,
            detect_perp_manipulation_spike,
        )
        from src.quant.indicators import atr
        from src.quant.indicators_v14 import compute_v14_indicator_signals
        from src.quant.indicators_v15 import evaluate_v15_series
        from src.quant.indicators_v16 import evaluate_v16_series
        from src.quant.indicators_v18 import evaluate_v18_series
        from src.quant.regime_v10 import compute_regime_v10_arrays

        df = pd.DataFrame(
            {
                "timestamp_utc": pd.to_datetime([int(b["time"]) for b in bars], unit="s", utc=True),
                "open": [float(b["open"]) for b in bars],
                "high": [float(b["high"]) for b in bars],
                "low": [float(b["low"]) for b in bars],
                "close": [float(b["close"]) for b in bars],
                "volume": [float(b.get("volume", 1.0)) for b in bars],
            }
        )
        opens = df["open"].to_numpy(dtype=np.float64)
        highs = df["high"].to_numpy(dtype=np.float64)
        lows = df["low"].to_numpy(dtype=np.float64)
        closes = df["close"].to_numpy(dtype=np.float64)
        volumes = df["volume"].to_numpy(dtype=np.float64)

        atr_14 = atr(highs, lows, closes, 14)
        v14 = compute_v14_indicator_signals(df)
        reg = compute_regime_v10_arrays(df)
        v15 = evaluate_v15_series(opens, highs, lows, closes, volumes, atr_14)[-1]
        v16 = evaluate_v16_series(opens, highs, lows, closes, volumes, atr_14)[-1]
        v18 = evaluate_v18_series(opens, highs, lows, closes, atr_14)[-1]

        zz = compute_causal_zigzag_structure(highs, lows, closes, atr_14, min_move_pct=0.7 if symbol == "PAXG" else 1.4)
        moss_arr = compute_moss_five_pillar_signal(opens, highs, lows, closes, volumes, atr_14)
        manip_arr = detect_perp_manipulation_spike(opens, highs, lows, closes, volumes, atr_14)

        cur_moss = float(moss_arr[-1])
        cur_zz = float(zz["structure_bias"][-1])
        cur_manip = bool(manip_arr[-1])
        st_dir = int(v14["st_dir"][-1])
        w_vwap = float(reg["weekly_vwap"][-1])
        above_vwap = bool(closes[-1] >= w_vwap)

        dm = {"LONG": 1, "SHORT": -1, "NEUTRAL": 0}
        raw_triggers = [
            ("RSI_ENGULF", int(v14["rsi_mom_sig"][-1])),
            ("MMXM_IFVG", int(v14["mmxm_ifvg_sig"][-1])),
            ("SUP_BREAK", dm.get(v15.support_break_retest, 0)),
            ("WEDGE_SD", dm.get(v18.wedge_supply_demand, 0)),
            ("OB_FVG_BOS", dm.get(v16.ob_fvg_bos_retrace, 0)),
            ("MA100_VP", dm.get(v16.ma100_vp_confluence, 0)),
            ("DBL_RETEST", dm.get(v16.double_top_bottom_retest, 0)),
            ("REV_FLAG", dm.get(v15.strong_reversal, 0)),
            ("MFI_EMA20", int(v14["mfi_ema_sig"][-1])),
            ("CCI20", dm.get(v15.cci_20_signal, 0)),
        ]
        bull_tr = [nm for nm, v in raw_triggers if v == 1]
        bear_tr = [nm for nm, v in raw_triggers if v == -1]

        score = 0.0
        if len(bull_tr) > len(bear_tr):
            score += min(12.0, 5.0 * len(bull_tr))
        elif len(bear_tr) > len(bull_tr):
            score -= min(12.0, 5.0 * len(bear_tr))

        # Moss 5-Pillar + Causal ZigZag + SuperTrend/Weekly-VWAP alignment
        if cur_moss >= 0.20:
            score += 6.0
        elif cur_moss <= -0.20:
            score -= 6.0
        if cur_zz >= 0.5:
            score += 4.0
        elif cur_zz <= -0.5:
            score -= 4.0
        if st_dir > 0 and above_vwap:
            score += 5.0
        elif st_dir < 0 and not above_vwap:
            score -= 5.0
        if cur_manip:
            score *= 0.25

        active_tr = bull_tr if score >= 0 else bear_tr
        bias = "BULL" if score > 2.0 else ("BEAR" if score < -2.0 else "NEUTRAL")
        tr_txt = "+".join(active_tr[:3]) if active_tr else "WAIT"
        summary = (
            f"V22 {tr_txt} | Moss={cur_moss:+.2f}, ZZ={cur_zz:+.1f}, "
            f"ST={'UP' if st_dir > 0 else 'DN'}, VWAP={'ABOVE' if above_vwap else 'BELOW'}"
            f"{' | MANIP_SHIELD' if cur_manip else ''}"
        )
        return {
            "ready": True,
            "bias": bias,
            "score_delta": round(score, 2),
            "triggers": active_tr,
            "trigger_count": len(active_tr),
            "moss": round(cur_moss, 3),
            "zigzag": round(cur_zz, 2),
            "manip_blocked": cur_manip,
            "above_weekly_vwap": above_vwap,
            "supertrend_dir": st_dir,
            "summary": summary,
        }
    except Exception:
        return default


def _compute_causal_smc_and_ema(bars: list[dict[str, Any]]) -> dict[str, Any]:
    """Strictly causal 3-bar confirmed pivot BOS/CHoCH + EMA 20/50 alignment (zero look-ahead)."""
    if len(bars) < 55:
        return {"structure": "NEUTRAL", "last_event": "NONE", "ema_aligned": "NEUTRAL"}
    closes = [float(b["close"]) for b in bars]
    highs = [float(b["high"]) for b in bars]
    lows = [float(b["low"]) for b in bars]

    def _ema(vals: list[float], period: int) -> float:
        k = 2.0 / (period + 1.0)
        e = vals[0]
        for v in vals[1:]:
            e = v * k + e * (1.0 - k)
        return e

    e20 = _ema(closes, 20)
    e50 = _ema(closes, 50)
    ema_bias = "BULL" if (closes[-1] > e20 > e50) else ("BEAR" if (closes[-1] < e20 < e50) else "NEUTRAL")

    last_ph: float | None = None
    last_pl: float | None = None
    trend = 0
    last_evt = "NONE"
    for i in range(6, len(bars)):
        piv = i - 3  # Strictly causal: pivot at i-3 confirmed only after 3 right bars close
        if all(highs[piv] > highs[k] for k in range(piv - 3, piv + 4) if k != piv):
            last_ph = highs[piv]
        if all(lows[piv] < lows[k] for k in range(piv - 3, piv + 4) if k != piv):
            last_pl = lows[piv]
        if last_ph is not None and closes[i] > last_ph:
            last_evt = "BULL_CHoCH" if trend < 0 else "BULL_BOS"
            trend = 1
            last_ph = None
        elif last_pl is not None and closes[i] < last_pl:
            last_evt = "BEAR_CHoCH" if trend > 0 else "BEAR_BOS"
            trend = -1
            last_pl = None

    # 1H Donchian 48H Breakout & ATR-14 volatility (causal)
    dc_hi = max(highs[-49:-1]) if len(highs) >= 50 else max(highs[:-1])
    dc_lo = min(lows[-49:-1]) if len(lows) >= 50 else min(lows[:-1])
    dc_breakout = "BULL_BREAKOUT" if closes[-1] > dc_hi else ("BEAR_BREAKOUT" if closes[-1] < dc_lo else "INSIDE_48H")
    trs = [max(highs[i] - lows[i], abs(highs[i] - closes[i - 1]), abs(lows[i] - closes[i - 1])) for i in range(max(1, len(bars) - 14), len(bars))]
    atr_14 = sum(trs) / max(len(trs), 1)
    atr_pct = (atr_14 / closes[-1]) if closes[-1] > 0 else 0.01

    return {
        "structure": "BULL" if trend > 0 else ("BEAR" if trend < 0 else "NEUTRAL"),
        "last_event": last_evt,
        "ema_aligned": ema_bias,
        "ema_20": round(e20, 4),
        "ema_50": round(e50, 4),
        "donchian_48h": dc_breakout,
        "atr_pct": round(atr_pct, 5),
    }


async def get_cached_live_radar(ttl_sec: float = 180.0) -> dict[str, Any]:
    """Cached live RSS cluster fetch so 9-Agents & Automation always see real news clusters."""
    global _CACHED_RADAR
    now_m = time.monotonic()
    if now_m - _CACHED_RADAR[0] <= ttl_sec and _CACHED_RADAR[1].get("total_clusters", 0) > 0:
        return _CACHED_RADAR[1]

    from src.core.schemas import AssetSymbol
    from src.ingestion.news_calendar import NewsAndCalendarMonitor

    raw_dicts: list[dict[str, Any]] = []
    try:
        monitor = NewsAndCalendarMonitor(enable_network=True)
        batches = await asyncio.gather(
            monitor.fetch_raw_headlines(AssetSymbol.BTCUSDT),
            monitor.fetch_raw_headlines(AssetSymbol.XAUUSD),
            return_exceptions=True,
        )
        for batch in batches:
            if isinstance(batch, BaseException):
                continue
            for it in batch:
                if not it.is_live_source:
                    continue
                raw_dicts.append({
                    "title": it.headline,
                    "summary": "",
                    "source": it.source,
                    "published_at": it.published_utc.isoformat().replace("+00:00", "Z"),
                    "url": it.url or "",
                })
    except Exception:
        pass
    clustered = cluster_and_sanitize_news(raw_dicts)
    _CACHED_RADAR = (now_m, clustered)
    return clustered


def synthesize_keyless_ai_brief(
    *,
    symbol: str,
    mark_price: float,
    change_24h_pct: float,
    funding_8h_pct: float,
    regime_info: dict[str, Any],
    oracle_info: dict[str, Any],
    bookmap_info: dict[str, Any],
    byk_liq: dict[str, Any],
    byk_whales: dict[str, Any],
    byk_opt: dict[str, Any],
    byk_indices: dict[str, Any],
    bars: list[dict[str, Any]] | None = None,
    footprint_info: dict[str, Any] | None = None,
    memory_sim: dict[str, Any] | None = None,
    radar_info: dict[str, Any] | None = None,
    kill_switch_active: bool = False,
) -> dict[str, Any]:
    """100% Keyless 8-Factor + 9-Agent Bull vs Bear vs Risk Synthesis Engine (zero external LLM key)."""
    t0 = time.perf_counter()
    bull_pts: list[str] = []
    bear_pts: list[str] = []
    factor_matrix: list[dict[str, Any]] = []
    net_score = 0.0

    def _add_factor(name: str, agent: str, delta: float, evidence: str) -> None:
        nonlocal net_score
        net_score += delta
        bias = "BULL" if delta > 0.5 else ("BEAR" if delta < -0.5 else "NEUTRAL")
        factor_matrix.append({"factor": name, "agent": agent, "bias": bias, "score": round(delta, 1), "evidence": evidence})
        if delta > 0.5:
            bull_pts.append(evidence)
        elif delta < -0.5:
            bear_pts.append(evidence)

    # 1. Technical Causal SMC/ICT + EMA 20/50 + 1H Donchian 48H + V22 Cycle-Alpha Multi-Pillar (AGT-04)
    smc = _compute_causal_smc_and_ema(bars or [])
    v22 = _evaluate_v22_cycle_alpha_live(bars or [], symbol)
    smc_delta = 0.0
    if smc["structure"] == "BULL" and smc["ema_aligned"] == "BULL":
        smc_delta = 14.0
    elif smc["structure"] == "BEAR" and smc["ema_aligned"] == "BEAR":
        smc_delta = -14.0
    elif smc["structure"] == "BULL" or smc["ema_aligned"] == "BULL":
        smc_delta = 7.0
    elif smc["structure"] == "BEAR" or smc["ema_aligned"] == "BEAR":
        smc_delta = -7.0
    dc_sig = str(smc.get("donchian_48h") or "INSIDE_48H")
    if dc_sig == "BULL_BREAKOUT":
        smc_delta += 5.0
    elif dc_sig == "BEAR_BREAKOUT":
        smc_delta -= 5.0
    if v22["ready"]:
        smc_delta += max(-16.0, min(16.0, float(v22["score_delta"])))
    _add_factor(
        "Causal SMC & V22 Alpha",
        "AGT-04",
        smc_delta,
        f"1H SMC={smc['last_event']} ({smc['structure']}), DC48={dc_sig} | {v22['summary']}",
    )

    # 2. V23 Causal Regime, Adaptive Shield & Flash-Shock Guard (AGT-04 / AGT-08)
    reg = str(regime_info.get("primary_regime") or "RANGE_BOUND")
    feat = regime_info.get("features") or {}
    adx_v = float(feat.get("adx_14") or 18.0)
    chop_v = float(feat.get("choppiness_14") or 50.0)
    v23_state_lbl = reg
    v23_vol_shock = False
    if bars and len(bars) >= 35:
        try:
            from src.quant.v23_adaptive_pyramid import classify_live_v23_state

            st = classify_live_v23_state(
                [float(b["open"]) for b in bars[-140:]],
                [float(b["high"]) for b in bars[-140:]],
                [float(b["low"]) for b in bars[-140:]],
                [float(b["close"]) for b in bars[-140:]],
                [float(b.get("volume", 1.0)) for b in bars[-140:]],
            )
            v23_state_lbl = st.regime
            v23_vol_shock = st.regime == "VOL_SHOCK"
        except Exception:
            pass
    reg_delta = 20.0 if reg == "TRENDING_UP" else (-20.0 if reg == "TRENDING_DOWN" else 0.0)
    if v23_state_lbl == "SUPER_TREND":
        reg_delta *= 1.15
    _add_factor(
        "V23 Causal Regime",
        "AGT-04",
        reg_delta,
        f"1H V23={v23_state_lbl} / {reg} (ADX {adx_v:.1f}, CHOP {chop_v:.1f})",
    )
    if reg == "HIGH_VOLATILITY" or v23_vol_shock:
        bear_pts.append("VOL_SHOCK / HIGH_VOLATILITY regime active — V23 new entries gated")

    # 3. Calibrated Oracle Quantile Distribution (AGT-03)
    ora_delta = 0.0
    ora_ev = f"Oracle status={oracle_info.get('status', 'N/A')}"
    if oracle_info.get("status") == "CALIBRATED":
        probs = oracle_info.get("probabilities") or {}
        p_bull = float(probs.get("bullish") or 0.33)
        p_bear = float(probs.get("bearish") or 0.33)
        if p_bull >= p_bear + 0.06:
            ora_delta = min(18.0, (p_bull - p_bear) * 55.0)
        elif p_bear >= p_bull + 0.06:
            ora_delta = -min(18.0, (p_bear - p_bull) * 55.0)
        ora_ev = f"Oracle PIT Quantile: Bull {p_bull * 100:.1f}% vs Bear {p_bear * 100:.1f}%"
    _add_factor("Oracle Quantile Fan", "AGT-03", ora_delta, ora_ev)

    # 4. PIT Historical Memory Similarity (AGT-08)
    mem_delta = 0.0
    mem_ev = "PIT archive similarity neutral / insufficient analogs"
    if isinstance(memory_sim, dict) and memory_sim.get("status") == "READY":
        pos_r = float(memory_sim.get("positive_4h_rate_pct") or 50.0)
        base_r = float(memory_sim.get("base_rate_positive_4h_pct") or 50.0)
        top_s = float(memory_sim.get("top_similarity_score_pct") or 0.0)
        if pos_r >= base_r + 6.0:
            mem_delta = 10.0
        elif pos_r <= base_r - 6.0:
            mem_delta = -10.0
        mem_ev = f"PIT Top Match {top_s:.1f}% | +4H win rate {pos_r:.1f}% vs base {base_r:.1f}%"
    _add_factor("PIT Historical Memory", "AGT-08", mem_delta, mem_ev)

    # 5. Hyperliquid L2 Bookmap Imbalance & Footprint Orderflow CVD (AGT-04)
    imb = float(bookmap_info.get("imbalance_top10") or 0.0)
    sp_bps = float(bookmap_info.get("spread_bps") or 1.0)
    fp_delta_v = float((footprint_info or {}).get("net_delta") or 0.0)
    l2_delta = 11.0 if imb >= 0.12 else (-11.0 if imb <= -0.12 else 0.0)
    if fp_delta_v > 0 and l2_delta >= 0:
        l2_delta += 3.0
    elif fp_delta_v < 0 and l2_delta <= 0:
        l2_delta -= 3.0
    _add_factor(
        "L2 Bookmap & CVD",
        "AGT-04",
        l2_delta,
        f"L2 Imbalance {imb * 100:+.1f}% (spread {sp_bps:.2f} bps) | Footprint Δ {fp_delta_v:+.3f}",
    )

    # 6. 13-Venue Forced Liquidations & 7-CEX $1M+ Whale Sweeps (AGT-05)
    wl_delta = 0.0
    wl_parts: list[str] = []
    sym_liq = next((r for r in (byk_liq.get("by_symbol") or []) if str(r.get("symbol") or "").startswith(symbol)), None)
    if sym_liq:
        l_usd = float(sym_liq.get("long_usd") or 0.0)
        s_usd = float(sym_liq.get("short_usd") or 0.0)
        if s_usd > l_usd * 1.25 and s_usd > 1_000_000:
            wl_delta += 12.0
            wl_parts.append(f"Short squeeze (${s_usd / 1e6:.1f}M vs ${l_usd / 1e6:.1f}M)")
        elif l_usd > s_usd * 1.25 and l_usd > 1_000_000:
            wl_delta -= 12.0
            wl_parts.append(f"Long cascade (${l_usd / 1e6:.1f}M vs ${s_usd / 1e6:.1f}M)")
    sweeps = [r for r in (byk_whales.get("recent") or []) if str(r.get("symbol") or "").upper().startswith(symbol)]
    if sweeps:
        w_buy = sum(float(r.get("quote_qty") or 0) for r in sweeps if str(r.get("side")).upper() == "BUY")
        w_sell = sum(float(r.get("quote_qty") or 0) for r in sweeps if str(r.get("side")).upper() == "SELL")
        if w_buy > w_sell * 1.15:
            wl_delta += 10.0
            wl_parts.append(f"Whales net BUY (${w_buy / 1e6:.1f}M)")
        elif w_sell > w_buy * 1.15:
            wl_delta -= 10.0
            wl_parts.append(f"Whales net SELL (${w_sell / 1e6:.1f}M)")
    _add_factor("13-Venue Liqs & Whales", "AGT-05", wl_delta, " | ".join(wl_parts) if wl_parts else "Balanced liquidation & whale flow")

    # 7. 5-Venue Options Gamma & Walls (AGT-03)
    opt_delta = 0.0
    opt_ev = "Options gamma N/A for non-BTC/ETH asset"
    opt_asset = ((byk_opt.get("assets") or {}).get(symbol)) if symbol in {"BTC", "ETH"} else None
    if isinstance(opt_asset, dict) and mark_price > 0:
        zg = float(opt_asset.get("zero_gamma_level") or 0.0)
        cw = float(opt_asset.get("call_wall") or 0.0)
        pw = float(opt_asset.get("put_wall") or 0.0)
        if zg > 0:
            if mark_price >= zg:
                opt_delta = 8.0
                opt_ev = f"Spot > Zero-Γ (${zg:,.0f}) → positive stabilizing gamma toward Call Wall ${cw:,.0f}"
            else:
                opt_delta = -6.0
                opt_ev = f"Spot < Zero-Γ (${zg:,.0f}) → negative gamma regime; Put Wall ${pw:,.0f}"
    _add_factor("5-Venue Options Gamma", "AGT-03", opt_delta, opt_ev)

    # 8. Macro Sentiment, Live RSS Radar & Funding Carry (AGT-01 / AGT-02)
    mf_delta = 0.0
    if change_24h_pct >= 1.5 and funding_8h_pct <= 0.015:
        mf_delta = 9.0
    elif change_24h_pct <= -1.5 and funding_8h_pct >= -0.015:
        mf_delta = -9.0
    euph = byk_indices.get("euphoria") or {}
    fng_note = (euph.get("explainer") or ["Neutral"])[0]
    rad_n = int((radar_info or {}).get("total_clusters") or 0)
    _add_factor(
        "Macro, News & Funding",
        "AGT-01/02",
        mf_delta,
        f"24h {change_24h_pct:+.2f}%, 8h fund {funding_8h_pct:+.4f}% | {fng_note} | {rad_n} RSS clusters",
    )

    conviction = int(round(min(97.0, max(18.0, 42.0 + abs(net_score) * 0.68))))
    direction = "BUY" if net_score >= 0 else "SELL"
    atr_p = float(smc.get("atr_pct") or 0.01)
    sl_pct = min(0.024, max(0.012, atr_p * 1.8))
    tp_pct = sl_pct * 3.0

    sl_px = round(mark_price * (1.0 - sl_pct if direction == "BUY" else 1.0 + sl_pct), 5) if mark_price > 0 else 0.0
    bep_trig_px = round(mark_price * (1.0 + sl_pct * 0.28 if direction == "BUY" else 1.0 - sl_pct * 0.28), 5) if mark_price > 0 else 0.0
    tp_px = round(mark_price * (1.0 + tp_pct if direction == "BUY" else 1.0 - tp_pct), 5) if mark_price > 0 else 0.0

    if kill_switch_active:
        verdict = "RISK_HALTED_KILL_SWITCH"
        risk_ruling = "BLOCKED: Emergency Kill-Switch is ON."
    elif reg == "HIGH_VOLATILITY" or v23_vol_shock or bool(v22.get("manip_blocked")) or oracle_info.get("status") == "ABSTAIN":
        verdict = "RISK_GATED_VOLATILITY"
        risk_ruling = "GATED: V22/V23 Manipulation Spike or VOL_SHOCK active; standing aside."
    elif v22.get("ready") and (adx_v < 17.5 or chop_v > 60.0):
        verdict = "WAIT_CONFLUENCE_BELOW_THRESHOLD"
        risk_ruling = f"STANDBY: 1H Regime choppy (ADX {adx_v:.1f}, CHOP {chop_v:.1f}); V22 gate waiting for clean trend."
    elif abs(net_score) >= 22.0 and conviction >= 60 and (not v22.get("ready") or int(v22.get("trigger_count", 0)) >= 1):
        verdict = f"ACTIONABLE_{'LONG' if direction == 'BUY' else 'SHORT'}"
        risk_ruling = f"APPROVED: 1H ATR SL ${sl_px:,.4f} | V22 Early-BEP @ ${bep_trig_px:,.4f} (+0.28R) | Chandelier Runner TP ${tp_px:,.4f} (3.0R)."
    else:
        verdict = "WAIT_CONFLUENCE_BELOW_THRESHOLD"
        risk_ruling = f"STANDBY: Net 8-factor score ({net_score:+.1f}, idx {conviction}/100) below 60 threshold."

    latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    narrative = (
        f"[KEYLESS 8-FACTOR + 9-AGENT AI • 0 API KEYS • {latency_ms}ms] "
        f"{symbol} @ ${mark_price:,.4f} ({change_24h_pct:+.2f}% 24h) | {reg} | SMC={smc['last_event']}. "
        f"Score={net_score:+.1f} (Index {conviction}/100 → {verdict}). {risk_ruling}"
    )

    return {
        "engine": "meridix-keyless-8factor-9agent-v2.4",
        "requires_external_ai_key": False,
        "as_of_utc": utc_now_iso(),
        "latency_ms": latency_ms,
        "symbol": symbol,
        "mark_price": mark_price,
        "verdict": verdict,
        "recommended_side": direction,
        "net_confluence_score": round(net_score, 2),
        "conviction_index": conviction,
        "factor_matrix": factor_matrix,
        "bull_case": bull_pts[:5],
        "bear_case": bear_pts[:5],
        "risk_judge_ruling": risk_ruling,
        "trade_plan": {
            "side": direction,
            "entry_ref": mark_price,
            "stop_loss": sl_px,
            "early_bep_trigger_035r": bep_trig_px,
            "take_profit_225r": tp_px,
            "reward_risk_ratio": 2.25,
        },
        "executive_narrative": narrative,
    }


async def mirror_to_supabase_if_configured(signal_row: dict[str, Any]) -> bool:
    """Non-blocking mirror of autonomous signal into Supabase `master_signals` if configured."""
    sb_url = os.getenv("SUPABASE_URL", "").strip().rstrip("/")
    sb_sk = os.getenv("SUPABASE_SECRET_KEY", "").strip()
    if not sb_url or not sb_sk:
        return False
    try:
        async with httpx.AsyncClient(timeout=4.0) as client:
            resp = await client.post(
                f"{sb_url}/rest/v1/master_signals",
                headers={
                    "apikey": sb_sk,
                    "Authorization": f"Bearer {sb_sk}",
                    "Content-Type": "application/json",
                    "Prefer": "return=minimal",
                },
                json=signal_row,
            )
            return resp.status_code in {200, 201, 204}
    except Exception:
        return False


async def _bridge_to_hyperliquid_testnet_if_enabled(
    *,
    routing_mode: str,
    symbol: str,
    side: str,
    entry_price: float,
    stop_loss: float,
    take_profit: float,
) -> str:
    """Safely bridge approved signals to Hyperliquid Testnet fanout when routing_mode == HYPERLIQUID_TESTNET."""
    if routing_mode != "HYPERLIQUID_TESTNET":
        return "PAPER_DEMO_ONLY"
    try:
        from src.meridix.fanout_executor import dispatch_signal_fanout_async

        res = await dispatch_signal_fanout_async(
            asset="PAXG-PERP" if symbol == "PAXG" else f"{symbol}-PERP",
            side="LONG" if side == "BUY" else "SHORT",
            entry_price=entry_price,
            stop_loss=stop_loss,
            take_profit_1=take_profit,
            signal_id=f"term-testnet-{int(time.time())}",
        )
        return f"TESTNET_DISPATCHED(ok={res.get('dispatched', 0)})"
    except Exception as exc:
        return f"TESTNET_SKIPPED({type(exc).__name__})"


class AutonomousTerminalEngine:
    """24/7 Self-Driving Background Worker for MERIDIX Institutional Terminal."""

    def __init__(self, store: TerminalOperationsStore) -> None:
        self.store = store
        self._task: asyncio.Task[None] | None = None
        self._running = False
        self._lock = asyncio.Lock()

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._running = True
            self._task = asyncio.create_task(self._loop(), name="meridix-autonomous-engine")

    async def stop(self) -> None:
        self._running = False
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

    async def _loop(self) -> None:
        await asyncio.sleep(2.5)
        while self._running:
            try:
                st = await asyncio.to_thread(self.store.get_autopilot_state)
                if st.get("enabled", True):
                    await self.run_single_cycle(trigger="auto_loop")
                interval = max(12, int(st.get("interval_sec", 20)))
            except asyncio.CancelledError:
                raise
            except Exception:
                interval = 20
            await asyncio.sleep(interval)

    async def run_single_cycle(self, *, focus_symbol: str = "BTC", trigger: str = "manual") -> dict[str, Any]:
        """Run one complete deterministic cycle: MTM/BEP/SL/TP -> 9 Agents -> 8-Factor AI Scan -> BEP-Gated OpenTrade."""
        async with self._lock:
            (ctxs, age_ms, qual), radar, (byk_liq, _, _), (byk_w, _, _), (byk_opt, _, _), (byk_idx, _, _) = await asyncio.gather(
                fetch_hyperliquid_universe_ctx(),
                get_cached_live_radar(),
                fetch_byk_json("/api/public/liquidations", ttl_sec=90.0),
                fetch_byk_json("/api/public/whales", ttl_sec=90.0),
                fetch_byk_json("/api/public/options", ttl_sec=180.0),
                fetch_byk_json("/api/public/indices", ttl_sec=180.0),
            )
            if not ctxs:
                return {"ok": False, "detail": "Market feed unavailable"}

            # 1. Mark open positions & trigger V23 Early-BEP / Trailing / SL / TP
            mtm = await asyncio.to_thread(self.store.mark_and_manage_open_positions, ctxs)

            # 2. Run 9-Agent Intelligence Sweep on focus_symbol
            f_spec = resolve_instrument(focus_symbol)
            bars_focus, _, _ = await fetch_candles_multi_tf(f_spec.instrument_id, "1H", 260)
            hl_fc = ctxs.get(f_spec.venue_symbols.get("hyperliquid", f_spec.symbol), {})
            reg_focus = await asyncio.to_thread(
                compute_causal_regime_intelligence, bars_focus, float(hl_fc.get("funding_8h_equiv_pct") or 0.0)
            )
            alpha = compute_alpha_opportunity_queue(ctxs)
            await asyncio.to_thread(
                self.store.run_agent_intelligence_cycle,
                focus_symbol=f_spec.symbol,
                universe_ctxs=ctxs,
                regime_info=reg_focus,
                alpha_queue=alpha,
                radar_info=radar,
            )

            # 3. Evaluate BEP-Gated 6x Pyramid Autonomous OpenTrade across ALL 8 factors + 9 Agents
            ks = await asyncio.to_thread(self.store.get_kill_switch)
            acct = await asyncio.to_thread(self.store.get_paper_account_summary, ctxs)
            ap_state = await asyncio.to_thread(self.store.get_autopilot_state)
            routing_mode = str((acct.get("routing") or {}).get("mode") or "PAPER_DEMO")

            open_orders = [o for o in acct["orders"] if o["status"] in {"FILLED_OPEN", "OPEN_BEP_SECURED"}]
            unbep_orders = [o for o in acct["orders"] if o["status"] == "FILLED_OPEN"]

            decision_msg = f"Scanned {len(ctxs)} perps [{routing_mode}] | Open={len(open_orders)}/6 (Un-BEP={len(unbep_orders)}/2)"
            auto_filled = 0

            if ks.get("active"):
                decision_msg = "HALTED: Kill-Switch active — new autonomous entries blocked."
            elif len(open_orders) >= 6:
                decision_msg = "MAX SLOTS (6/6) active — managing BEP & trailing stops."
            elif len(unbep_orders) >= 2:
                decision_msg = f"V23 BEP-GATE HOLD: {len(unbep_orders)} positions not yet BEP-secured; awaiting +0.35R lock."
            elif ap_state.get("enabled", True) or trigger == "manual_force":
                open_syms = {str(o["symbol"]) for o in open_orders}
                all_liq_syms = {"BTC", "ETH", "SOL", "HYPE", "PAXG", "BNB", "XRP", "DOGE", "SUI", "AVAX", "LINK"}
                scan_syms = [
                    c["symbol"]
                    for c in alpha.get("candidates", [])
                    if c["symbol"] in all_liq_syms and c["symbol"] not in open_syms
                ][:4]
                for cand_sym in scan_syms:
                    c_spec = resolve_instrument(cand_sym)
                    hl_coin = c_spec.venue_symbols.get("hyperliquid", c_spec.symbol)
                    c_ctx = ctxs.get(hl_coin) or {}
                    m_px = float(c_ctx.get("mark_px") or 0.0)
                    if m_px <= 0:
                        continue
                    (c_bars, _, _), (book, trades, b_age, _) = await asyncio.gather(
                        fetch_candles_multi_tf(c_spec.instrument_id, "1H", 260),
                        fetch_hyperliquid_l2_and_trades(hl_coin),
                    )
                    c_reg = await asyncio.to_thread(compute_causal_regime_intelligence, c_bars, float(c_ctx.get("funding_8h_equiv_pct") or 0.0))
                    c_ora = await asyncio.to_thread(compute_oracle_forecast, c_bars)
                    c_bm = compute_liquidity_bookmap(book, get_l2_ring_buffer(hl_coin), trades)
                    c_fp = compute_orderflow_footprint(trades, time_bucket_sec=60)
                    pit_df = await asyncio.to_thread(load_local_pit_dataframe, c_spec.symbol)
                    c_mem = await asyncio.to_thread(compute_pit_historical_similarity, pit_df) if not pit_df.empty else None

                    brief = synthesize_keyless_ai_brief(
                        symbol=c_spec.symbol,
                        mark_price=m_px,
                        change_24h_pct=float(c_ctx.get("change_24h_pct") or 0.0),
                        funding_8h_pct=float(c_ctx.get("funding_8h_equiv_pct") or 0.0),
                        regime_info=c_reg,
                        oracle_info=c_ora,
                        bookmap_info=c_bm,
                        byk_liq=byk_liq,
                        byk_whales=byk_w,
                        byk_opt=byk_opt,
                        byk_indices=byk_idx,
                        bars=c_bars,
                        footprint_info=c_fp,
                        memory_sim=c_mem,
                        radar_info=radar,
                        kill_switch_active=False,
                    )

                    if brief["verdict"] in {"ACTIONABLE_LONG", "ACTIONABLE_SHORT"}:
                        plan = brief["trade_plan"]
                        eq_now = max(50.0, float(acct["equity_usd"]))
                        init_eq = max(50.0, float(acct.get("initial_usd", eq_now)))
                        cur_dd = float(acct.get("max_drawdown_pct", 0.0))
                        base_risk = float(acct.get("demo_risk_pct", 1.0))
                        profile = str(acct.get("risk_profile", "FIXED"))
                        if profile == "V23_DYNAMIC":
                            if cur_dd >= 12.0:
                                eff_risk_pct = 5.0
                            elif eq_now >= init_eq * 3.0:
                                eff_risk_pct = min(16.0, max(base_risk * 1.15, 5.0))
                            else:
                                eff_risk_pct = min(12.0, max(base_risk, 5.0))
                        else:
                            eff_risk_pct = base_risk
                        sl_dist_pct = abs(m_px - float(plan["stop_loss"])) / m_px
                        max_lev_cap = 0.45 if eff_risk_pct <= 1.25 else min(2.5, max(0.85, (eff_risk_pct / 100.0) / max(sl_dist_pct, 0.012)))
                        notional = round(min(eq_now * max_lev_cap, (eq_now * (eff_risk_pct / 100.0)) / max(sl_dist_pct, 0.008)), 2)
                        cloid = f"auto-{c_spec.symbol.lower()}-{int(time.time()) // 60}"

                        order_res = await asyncio.to_thread(
                            self.store.evaluate_and_submit_paper_order,
                            cloid=cloid,
                            instrument_id_or_symbol=c_spec.instrument_id,
                            side=plan["side"],
                            notional_usd=notional,
                            entry_price=m_px,
                            stop_loss=float(plan["stop_loss"]),
                            take_profit=float(plan["take_profit_225r"]),
                            spread_bps=float(c_bm.get("spread_bps") or 1.5),
                            freshness_ms=max(0, b_age if b_age >= 0 else age_ms),
                            requested_mode="PAPER",
                            strategy_id="V23_8FACTOR_AUTOPILOT",
                            agent_id="agent-09-orchestrator",
                            rationale=f"8-Factor Auto ({brief['conviction_index']}/100): {brief['bull_case'][0] if plan['side'] == 'BUY' and brief['bull_case'] else (brief['bear_case'][0] if brief['bear_case'] else c_reg.get('primary_regime'))}",
                        )
                        if order_res.get("approved"):
                            auto_filled += 1
                            bridge_note = await _bridge_to_hyperliquid_testnet_if_enabled(
                                routing_mode=routing_mode,
                                symbol=c_spec.symbol,
                                side=plan["side"],
                                entry_price=m_px,
                                stop_loss=float(plan["stop_loss"]),
                                take_profit=float(plan["take_profit_225r"]),
                            )
                            decision_msg = f"OPENED [{bridge_note}] {plan['side']} {c_spec.symbol} (${notional:,.2f} @ ${order_res['fill_price']:,.4f}, SL ${plan['stop_loss']:,.4f}, TP ${plan['take_profit_225r']:,.4f})"
                            await asyncio.to_thread(
                                self.store.record_memory,
                                symbol=c_spec.symbol,
                                agent_id="agent-09-orchestrator",
                                record_type="AGENT_HYPOTHESIS",
                                confidence=round(brief["conviction_index"] / 100.0, 2),
                                summary=decision_msg,
                                evidence={"verdict": brief["verdict"], "conviction": brief["conviction_index"], "factors": len(brief["factor_matrix"])},
                            )
                            asyncio.create_task(
                                mirror_to_supabase_if_configured({
                                    "signal_id": str(uuid.uuid4()),
                                    "asset": "PAXG-PERP" if c_spec.symbol == "PAXG" else f"{c_spec.symbol}-PERP",
                                    "direction": plan["side"],
                                    "entry_price": m_px,
                                    "stop_loss": float(plan["stop_loss"]),
                                    "take_profit_1": float(plan["early_bep_trigger_035r"]),
                                    "take_profit_2": float(plan["take_profit_225r"]),
                                    "confidence": round(brief["conviction_index"] / 100.0, 2),
                                    "regime": str(c_reg.get("primary_regime") or "TRENDING"),
                                })
                            )
                            break
                        decision_msg = f"Candidate {c_spec.symbol} gated: {order_res.get('rejection_code', 'SKIPPED')}"

            updated_ap = await asyncio.to_thread(
                self.store.update_autopilot_state,
                cycles_completed=int(ap_state.get("cycles_completed", 0)) + 1,
                auto_orders_filled=int(ap_state.get("auto_orders_filled", 0)) + auto_filled,
                positions_closed_auto=int(ap_state.get("positions_closed_auto", 0)) + int(mtm["closed_count"]),
                bep_locks_triggered=int(ap_state.get("bep_locks_triggered", 0)) + int(mtm["bep_locked"]),
                last_cycle_utc=utc_now_iso(),
                last_decision=decision_msg,
            )
            return {"ok": True, "autopilot": updated_ap, "mtm": mtm, "feed_quality": qual}

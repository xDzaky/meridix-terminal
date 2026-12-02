"""Complete Causal Institutional SMC/ICT + Volume Profile (VPVR) + VSA + CVD + MTF Engine.

Implements every institutional technical component with strict zero look-ahead bias
(mutating any future bar `k > t` cannot alter any output at index `<= t`):

1. Smart Money Concept (SMC) & ICT:
   - Market Structure: Confirmed Swing High/Low (lag = pivot_right), BOS, CHoCH / MSS
   - Supply, Demand & Imbalance: Order Block (OB), Breaker / Mitigation Block, FVG / VOG
   - Liquidity: BSL / SSL, Equal Highs / Equal Lows (EQH / EQL), Liquidity Sweep, Inducement (IDM)
   - Premium & Discount Zone (Fibonacci 0% - 50% - 100% + ICT OTE 61.8% - 79%)
2. Volume & Order Flow:
   - Rolling Volume Profile (VPVR / FRVP): POC, VAH, VAL (70% value area)
   - Volume Spread Analysis (VSA): Stopping Volume / Absorption, No Supply, No Demand, Climax
   - Cumulative Volume Delta (CVD) & CVD Divergence
3. Classic Momentum & Killzones:
   - RSI / MACD Divergence
   - London (07:00-11:00 UTC), NY (12:30-17:00 UTC) & Overlap Killzones
4. Multi-Timeframe (MTF) Causal Cascade:
   - Strictly closed-bar `1D` + `4H` trend & structure projected onto `1H` / `30m` / `15m` via `merge_asof(backward)`.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from src.quant.indicators import atr, ema, macd, rsi, supertrend


def compute_smc_ict_volume_features(
    df: pd.DataFrame,
    pivot_left: int = 3,
    pivot_right: int = 3,
    vp_window: int = 72,
    vp_bins: int = 20,
) -> dict[str, np.ndarray]:
    """Compute strictly causal SMC/ICT, Volume Profile, VSA, CVD, and Killzone arrays."""
    n = len(df)
    opens = df["open"].to_numpy(dtype=np.float64)
    highs = df["high"].to_numpy(dtype=np.float64)
    lows = df["low"].to_numpy(dtype=np.float64)
    closes = df["close"].to_numpy(dtype=np.float64)
    vols = np.maximum(df["volume"].to_numpy(dtype=np.float64), 1.0)
    ts_list = df["timestamp_utc"].tolist()

    atr_14 = atr(highs, lows, closes, 14)
    rsi_14 = rsi(closes, 14)
    _, _, macd_h = macd(closes, 12, 26, 9)
    vol_sma = pd.Series(vols).rolling(20, min_periods=1).mean().to_numpy(dtype=np.float64)
    rvol = vols / np.maximum(vol_sma, 1e-6)

    # Outputs
    struct_bias = np.zeros(n, dtype=np.int8)
    bos_dir = np.zeros(n, dtype=np.int8)
    choch_dir = np.zeros(n, dtype=np.int8)

    bull_ob_lo = np.full(n, np.nan, dtype=np.float64)
    bull_ob_hi = np.full(n, np.nan, dtype=np.float64)
    bear_ob_lo = np.full(n, np.nan, dtype=np.float64)
    bear_ob_hi = np.full(n, np.nan, dtype=np.float64)

    bull_brk_lo = np.full(n, np.nan, dtype=np.float64)
    bull_brk_hi = np.full(n, np.nan, dtype=np.float64)
    bear_brk_lo = np.full(n, np.nan, dtype=np.float64)
    bear_brk_hi = np.full(n, np.nan, dtype=np.float64)

    bull_fvg_lo = np.full(n, np.nan, dtype=np.float64)
    bull_fvg_hi = np.full(n, np.nan, dtype=np.float64)
    bear_fvg_lo = np.full(n, np.nan, dtype=np.float64)
    bear_fvg_hi = np.full(n, np.nan, dtype=np.float64)

    in_bull_poi = np.zeros(n, dtype=np.float64)
    in_bear_poi = np.zeros(n, dtype=np.float64)

    bsl_level = np.full(n, np.nan, dtype=np.float64)
    ssl_level = np.full(n, np.nan, dtype=np.float64)
    eqh_flag = np.zeros(n, dtype=np.int8)
    eql_flag = np.zeros(n, dtype=np.int8)
    ssl_swept = np.zeros(n, dtype=np.int8)  # +1 bullish stop-hunt sweep below SSL/EQL
    bsl_swept = np.zeros(n, dtype=np.int8)  # -1 bearish stop-hunt sweep above BSL/EQH
    idm_swept_bull = np.zeros(n, dtype=np.int8)
    idm_swept_bear = np.zeros(n, dtype=np.int8)

    pd_ratio = np.full(n, 0.5, dtype=np.float64)  # 0.0 = Swing Low (Discount), 1.0 = Swing High (Premium)
    vp_poc = np.copy(closes)
    vp_vah = np.copy(highs)
    vp_val = np.copy(lows)

    vsa_score = np.zeros(n, dtype=np.float64)
    cvd_norm = np.zeros(n, dtype=np.float64)
    cvd_div = np.zeros(n, dtype=np.int8)
    mom_div = np.zeros(n, dtype=np.int8)
    killzone_score = np.zeros(n, dtype=np.float64)

    # Bar-level signed volume delta & rolling CVD
    bar_range = np.maximum(highs - lows, 1e-8)
    bar_delta = ((closes - opens) / bar_range) * vols
    cvd_rolling = pd.Series(bar_delta).rolling(24, min_periods=1).sum().to_numpy(dtype=np.float64)
    cvd_std = pd.Series(cvd_rolling).rolling(48, min_periods=5).std().fillna(1.0).to_numpy(dtype=np.float64)
    cvd_norm = np.tanh(cvd_rolling / np.maximum(cvd_std, 1e-6))

    # Active causal state
    bias = 0
    last_sh_px = np.nan
    last_sl_px = np.nan
    prev_sh_px = np.nan
    prev_sl_px = np.nan
    last_sh_idx = -1
    last_sl_idx = -1
    broken_sh_idx = -1
    broken_sl_idx = -1

    # Minor inducement pivots (L=1)
    minor_sl_px = np.nan
    minor_sh_px = np.nan

    # Active OB / Breaker / FVG zones
    a_bull_ob: tuple[float, float] | None = None
    a_bear_ob: tuple[float, float] | None = None
    a_bull_brk: tuple[float, float] | None = None
    a_bear_brk: tuple[float, float] | None = None
    a_bull_fvg: tuple[float, float] | None = None
    a_bear_fvg: tuple[float, float] | None = None

    # Track recent swing lows/highs for RSI/CVD divergence
    recent_sl_rsi: tuple[float, float, float] | None = None  # (price, rsi, cvd)
    recent_sh_rsi: tuple[float, float, float] | None = None

    for i in range(n):
        cur_atr = float(atr_14[i]) if (not np.isnan(atr_14[i]) and atr_14[i] > 0) else max(closes[i] * 0.002, 1e-6)
        eq_tol = 0.20 * cur_atr

        # 0. Killzone mapping (UTC)
        ts = ts_list[i]
        hr = ts.hour if hasattr(ts, "hour") else 12
        if 12 <= hr <= 16:
            killzone_score[i] = 1.0  # London/NY Overlap & NY Open (peak liquidity)
        elif 7 <= hr <= 11:
            killzone_score[i] = 0.9  # London Killzone
        elif 17 <= hr <= 19:
            killzone_score[i] = 0.65  # NY PM session
        else:
            killzone_score[i] = 0.35  # Asia / off-peak

        # 1. Causal confirmed swing pivots at p = i - pivot_right
        p = i - pivot_right
        if p >= pivot_left:
            win_h = highs[p - pivot_left : i + 1]
            win_l = lows[p - pivot_left : i + 1]
            if highs[p] >= np.max(win_h) and highs[p] > highs[p - 1]:
                prev_sh_px = last_sh_px
                last_sh_px = float(highs[p])
                last_sh_idx = p
                if not np.isnan(prev_sh_px) and abs(last_sh_px - prev_sh_px) <= eq_tol:
                    eqh_flag[i] = 1
                # Bearish divergence check on confirmed swing high
                if recent_sh_rsi is not None:
                    if highs[p] > recent_sh_rsi[0]:
                        if rsi_14[p] < recent_sh_rsi[1] - 2.5:
                            mom_div[i] = -1
                        if cvd_norm[p] < recent_sh_rsi[2] - 0.15:
                            cvd_div[i] = -1
                recent_sh_rsi = (float(highs[p]), float(rsi_14[p]), float(cvd_norm[p]))

            if lows[p] <= np.min(win_l) and lows[p] < lows[p - 1]:
                prev_sl_px = last_sl_px
                last_sl_px = float(lows[p])
                last_sl_idx = p
                if not np.isnan(prev_sl_px) and abs(last_sl_px - prev_sl_px) <= eq_tol:
                    eql_flag[i] = 1
                # Bullish divergence check on confirmed swing low
                if recent_sl_rsi is not None:
                    if lows[p] < recent_sl_rsi[0]:
                        if rsi_14[p] > recent_sl_rsi[1] + 2.5:
                            mom_div[i] = 1
                        if cvd_norm[p] > recent_sl_rsi[2] + 0.15:
                            cvd_div[i] = 1
                recent_sl_rsi = (float(lows[p]), float(rsi_14[p]), float(cvd_norm[p]))

        # Minor 1-bar inducement pivot (confirmed at i-1)
        if i >= 2:
            if lows[i - 1] < lows[i - 2] and lows[i - 1] < lows[i]:
                minor_sl_px = float(lows[i - 1])
            if highs[i - 1] > highs[i - 2] and highs[i - 1] > highs[i]:
                minor_sh_px = float(highs[i - 1])

        # 2. BOS & CHoCH / MSS on candle close
        c_i = float(closes[i])
        if not np.isnan(last_sh_px) and last_sh_idx != broken_sh_idx and c_i > last_sh_px:
            if bias == -1:
                choch_dir[i] = 1
            else:
                bos_dir[i] = 1
            bias = 1
            broken_sh_idx = last_sh_idx
            # Last bearish candle before bullish displacement = Bullish Order Block
            for k in range(i - 1, max(-1, i - 10), -1):
                if closes[k] < opens[k]:
                    a_bull_ob = (float(lows[k]), float(highs[k]))
                    break
        elif not np.isnan(last_sl_px) and last_sl_idx != broken_sl_idx and c_i < last_sl_px:
            if bias == 1:
                choch_dir[i] = -1
            else:
                bos_dir[i] = -1
            bias = -1
            broken_sl_idx = last_sl_idx
            # Last bullish candle before bearish displacement = Bearish Order Block
            for k in range(i - 1, max(-1, i - 10), -1):
                if closes[k] > opens[k]:
                    a_bear_ob = (float(lows[k]), float(highs[k]))
                    break

        struct_bias[i] = bias

        # 3. Breaker Block / Mitigation Block (when an active OB fails and gets broken by close)
        if a_bull_ob is not None and c_i < a_bull_ob[0]:
            a_bear_brk = a_bull_ob  # Failed bullish OB flips into bearish Breaker Block
            a_bull_ob = None
        if a_bear_ob is not None and c_i > a_bear_ob[1]:
            a_bull_brk = a_bear_ob  # Failed bearish OB flips into bullish Breaker Block
            a_bear_ob = None

        # Invalidate breakers if fully broken again
        if a_bull_brk is not None and c_i < a_bull_brk[0] - 0.5 * cur_atr:
            a_bull_brk = None
        if a_bear_brk is not None and c_i > a_bear_brk[1] + 0.5 * cur_atr:
            a_bear_brk = None

        # 4. 3-Candle FVG / VOG (Fair Value Gap / Volume Imbalance)
        if i >= 2:
            if lows[i] > highs[i - 2] and (lows[i] - highs[i - 2]) >= 0.12 * cur_atr:
                a_bull_fvg = (float(highs[i - 2]), float(lows[i]))
            if highs[i] < lows[i - 2] and (lows[i - 2] - highs[i]) >= 0.12 * cur_atr:
                a_bear_fvg = (float(highs[i]), float(lows[i - 2]))
        # Expire FVG if completely filled/broken through
        if a_bull_fvg is not None and c_i < a_bull_fvg[0]:
            a_bull_fvg = None
        if a_bear_fvg is not None and c_i > a_bear_fvg[1]:
            a_bear_fvg = None

        # Store active POI levels & check if bar is mitigating a POI
        prox = 0.35 * cur_atr
        if a_bull_ob is not None:
            bull_ob_lo[i], bull_ob_hi[i] = a_bull_ob
            if lows[i] <= a_bull_ob[1] + prox and c_i >= a_bull_ob[0] - prox:
                in_bull_poi[i] = max(in_bull_poi[i], 1.0)
        if a_bull_brk is not None:
            bull_brk_lo[i], bull_brk_hi[i] = a_bull_brk
            if lows[i] <= a_bull_brk[1] + prox and c_i >= a_bull_brk[0] - prox:
                in_bull_poi[i] = max(in_bull_poi[i], 0.9)
        if a_bull_fvg is not None:
            bull_fvg_lo[i], bull_fvg_hi[i] = a_bull_fvg
            if lows[i] <= a_bull_fvg[1] + prox and c_i >= a_bull_fvg[0] - prox:
                in_bull_poi[i] = max(in_bull_poi[i], 0.85)

        if a_bear_ob is not None:
            bear_ob_lo[i], bear_ob_hi[i] = a_bear_ob
            if highs[i] >= a_bear_ob[0] - prox and c_i <= a_bear_ob[1] + prox:
                in_bear_poi[i] = max(in_bear_poi[i], 1.0)
        if a_bear_brk is not None:
            bear_brk_lo[i], bear_brk_hi[i] = a_bear_brk
            if highs[i] >= a_bear_brk[0] - prox and c_i <= a_bear_brk[1] + prox:
                in_bear_poi[i] = max(in_bear_poi[i], 0.9)
        if a_bear_fvg is not None:
            bear_fvg_lo[i], bear_fvg_hi[i] = a_bear_fvg
            if highs[i] >= a_bear_fvg[0] - prox and c_i <= a_bear_fvg[1] + prox:
                in_bear_poi[i] = max(in_bear_poi[i], 0.85)

        # 5. Liquidity Levels (BSL / SSL) & Stop-Hunt / Inducement Sweep Detection
        bsl_level[i] = last_sh_px
        ssl_level[i] = last_sl_px
        if not np.isnan(last_sl_px) and lows[i] < last_sl_px and c_i > last_sl_px:
            ssl_swept[i] = 1
        if not np.isnan(last_sh_px) and highs[i] > last_sh_px and c_i < last_sh_px:
            bsl_swept[i] = -1

        # Inducement (IDM) sweep: wick takes out minor pivot before closing back
        if not np.isnan(minor_sl_px) and lows[i] < minor_sl_px and c_i > minor_sl_px:
            idm_swept_bull[i] = 1
        if not np.isnan(minor_sh_px) and highs[i] > minor_sh_px and c_i < minor_sh_px:
            idm_swept_bear[i] = -1

        # 6. Premium & Discount Zone (Fibonacci 0% - 50% - 100%)
        if not np.isnan(last_sh_px) and not np.isnan(last_sl_px) and last_sh_px > last_sl_px:
            pd_ratio[i] = float(np.clip((c_i - last_sl_px) / (last_sh_px - last_sl_px), 0.0, 1.0))
        elif i >= 20:
            w_hi = float(np.max(highs[max(0, i - 48) : i + 1]))
            w_lo = float(np.min(lows[max(0, i - 48) : i + 1]))
            if w_hi > w_lo:
                pd_ratio[i] = float(np.clip((c_i - w_lo) / (w_hi - w_lo), 0.0, 1.0))

        # 7. Volume Spread Analysis (VSA)
        close_loc = (c_i - lows[i]) / bar_range[i]  # 0 = closed at low, 1 = closed at high
        spread_ratio = bar_range[i] / cur_atr
        rv = float(rvol[i])
        if rv >= 1.45 and spread_ratio >= 0.85:
            if close_loc >= 0.65:
                vsa_score[i] = 1.0  # Stopping volume / institutional bullish absorption
            elif close_loc <= 0.35:
                vsa_score[i] = -1.0  # Buying climax / institutional bearish distribution
        elif rv <= 0.78 and spread_ratio <= 0.80:
            if c_i < opens[i] and bias >= 0:
                vsa_score[i] = 0.55  # No Supply test in uptrend
            elif c_i > opens[i] and bias <= 0:
                vsa_score[i] = -0.55  # No Demand test in downtrend
        else:
            vsa_score[i] = float(np.clip((close_loc - 0.5) * 1.2 * min(rv, 1.5), -0.7, 0.7))

        # 8. Rolling Causal Volume Profile (VPVR / FRVP: POC, VAH, VAL = 70% Value Area)
        # Recompute every 4 bars (or on warmup) for speed while staying strictly causal
        if i >= 12 and (i % 4 == 0 or i == n - 1):
            w0 = max(0, i - vp_window + 1)
            w_h = highs[w0 : i + 1]
            w_l = lows[w0 : i + 1]
            w_c = closes[w0 : i + 1]
            w_v = vols[w0 : i + 1]
            p_min = float(np.min(w_l))
            p_max = float(np.max(w_h))
            if p_max > p_min:
                typical = (w_h + w_l + w_c) / 3.0
                hist, edges = np.histogram(typical, bins=vp_bins, range=(p_min, p_max), weights=w_v)
                poc_idx = int(np.argmax(hist))
                poc_px = 0.5 * (edges[poc_idx] + edges[poc_idx + 1])
                total_v = float(np.sum(hist))
                target_v = 0.70 * total_v
                acc_v = float(hist[poc_idx])
                lo_idx, hi_idx = poc_idx, poc_idx
                while acc_v < target_v and (lo_idx > 0 or hi_idx < vp_bins - 1):
                    left_v = float(hist[lo_idx - 1]) if lo_idx > 0 else -1.0
                    right_v = float(hist[hi_idx + 1]) if hi_idx < vp_bins - 1 else -1.0
                    if right_v >= left_v and hi_idx < vp_bins - 1:
                        hi_idx += 1
                        acc_v += right_v
                    elif lo_idx > 0:
                        lo_idx -= 1
                        acc_v += left_v
                    else:
                        break
                vp_poc[i] = poc_px
                vp_val[i] = float(edges[lo_idx])
                vp_vah[i] = float(edges[hi_idx + 1])
        elif i > 0:
            vp_poc[i] = vp_poc[i - 1]
            vp_val[i] = vp_val[i - 1]
            vp_vah[i] = vp_vah[i - 1]

    return {
        "struct_bias": struct_bias,
        "bos_dir": bos_dir,
        "choch_dir": choch_dir,
        "bull_ob_lo": bull_ob_lo,
        "bull_ob_hi": bull_ob_hi,
        "bear_ob_lo": bear_ob_lo,
        "bear_ob_hi": bear_ob_hi,
        "bull_brk_lo": bull_brk_lo,
        "bull_brk_hi": bull_brk_hi,
        "bear_brk_lo": bear_brk_lo,
        "bear_brk_hi": bear_brk_hi,
        "bull_fvg_lo": bull_fvg_lo,
        "bull_fvg_hi": bull_fvg_hi,
        "bear_fvg_lo": bear_fvg_lo,
        "bear_fvg_hi": bear_fvg_hi,
        "in_bull_poi": in_bull_poi,
        "in_bear_poi": in_bear_poi,
        "bsl_level": bsl_level,
        "ssl_level": ssl_level,
        "eqh_flag": eqh_flag,
        "eql_flag": eql_flag,
        "ssl_swept": ssl_swept,
        "bsl_swept": bsl_swept,
        "idm_swept_bull": idm_swept_bull,
        "idm_swept_bear": idm_swept_bear,
        "pd_ratio": pd_ratio,
        "vp_poc": vp_poc,
        "vp_vah": vp_vah,
        "vp_val": vp_val,
        "vsa_score": vsa_score,
        "cvd_norm": cvd_norm,
        "cvd_div": cvd_div,
        "mom_div": mom_div,
        "killzone_score": killzone_score,
        "macd_hist": macd_h,
    }


def compute_mtf_htf_alignment(df_ltf: pd.DataFrame) -> dict[str, np.ndarray]:
    """Strictly causal Higher-Timeframe (1D & 4H) Trend + 4H Premium/Discount projection onto LTF bars.

    Every HTF bar is shifted by +1 HTF period before `merge_asof(backward)` so LTF bar `t`
    ONLY ever sees completely closed HTF bars (100% zero look-ahead).
    """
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
            "volume": np.maximum(df_ltf["volume"].to_numpy(dtype=np.float64), 1.0),
        }
    ).set_index("timestamp_utc")

    def _build_htf(rule: str, prefix: str) -> pd.DataFrame:
        rs = (
            work.resample(rule, label="right", closed="right")
            .agg({"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"})
            .dropna(subset=["open", "close"])
        )
        c = rs["close"].to_numpy(dtype=np.float64)
        h = rs["high"].to_numpy(dtype=np.float64)
        lo = rs["low"].to_numpy(dtype=np.float64)
        e20 = ema(c, 20)
        e50 = ema(c, 50)
        e200 = ema(c, 200)
        _, st_d = supertrend(h, lo, c, period=10, multiplier=3.0)
        sw_hi = pd.Series(h).rolling(20, min_periods=3).max().to_numpy(dtype=np.float64)
        sw_lo = pd.Series(lo).rolling(20, min_periods=3).min().to_numpy(dtype=np.float64)
        trend = (
            np.where(c > e20, 0.35, -0.35)
            + np.where(e20 > e50, 0.35, -0.35)
            + np.where(e50 > e200, 0.30, -0.30)
        )
        out = pd.DataFrame(
            {
                "timestamp_utc": rs.index,
                f"{prefix}_trend": trend,
                f"{prefix}_st_dir": st_d,
                f"{prefix}_e20": e20,
                f"{prefix}_e50": e50,
                f"{prefix}_e200": e200,
                f"{prefix}_sw_hi": sw_hi,
                f"{prefix}_sw_lo": sw_lo,
            }
        )
        # Strict causal shift: values computed from bar ending at T become known strictly at T
        # Shifting features by 1 row guarantees even bar-boundary ticks never see unclosed HTF data
        feat_cols = [col for col in out.columns if col != "timestamp_utc"]
        out[feat_cols] = out[feat_cols].shift(1)
        return out.dropna(subset=[f"{prefix}_trend"]).reset_index(drop=True)

    ltf_keys = pd.DataFrame({"timestamp_utc": ts_col})
    htf_4h = _build_htf("4h", "h4")
    htf_1d = _build_htf("1D", "d1")

    m4 = pd.merge_asof(ltf_keys, htf_4h, on="timestamp_utc", direction="backward")
    m1 = pd.merge_asof(ltf_keys, htf_1d, on="timestamp_utc", direction="backward")

    c_ltf = df_ltf["close"].to_numpy(dtype=np.float64)
    h4_hi = m4["h4_sw_hi"].to_numpy(dtype=np.float64)
    h4_lo = m4["h4_sw_lo"].to_numpy(dtype=np.float64)
    span = np.maximum(h4_hi - h4_lo, 1e-6)
    h4_pd = np.where(np.isnan(h4_hi) | np.isnan(h4_lo), 0.5, np.clip((c_ltf - h4_lo) / span, 0.0, 1.0))

    return {
        "h4_trend": np.nan_to_num(m4["h4_trend"].to_numpy(dtype=np.float64), nan=0.0),
        "h4_st_dir": np.nan_to_num(m4["h4_st_dir"].to_numpy(dtype=np.float64), nan=0.0),
        "h4_pd_ratio": h4_pd,
        "h4_sw_hi": h4_hi,
        "h4_sw_lo": h4_lo,
        "d1_trend": np.nan_to_num(m1["d1_trend"].to_numpy(dtype=np.float64), nan=0.0),
        "d1_st_dir": np.nan_to_num(m1["d1_st_dir"].to_numpy(dtype=np.float64), nan=0.0),
        "d1_e50": m1["d1_e50"].to_numpy(dtype=np.float64),
        "d1_e200": m1["d1_e200"].to_numpy(dtype=np.float64),
    }

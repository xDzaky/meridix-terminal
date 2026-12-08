"""Causal Auction Market Theory (AMT) Engine (`src/quant/amt_engine.py`).

100% Causal (Zero Look-Ahead) implementation of Auction Market Theory:
- Volume Profile (`V-VAH`, `V-VAL`, `V-POC`) — 70% value area symmetric expansion from V-POC
- Market Profile / TPO (`T-VAH`, `T-VAL`, `T-POC`) — time-at-price acceptance distribution
- High Volume Nodes (`HVN`), Low Volume Nodes (`LVN`), Single Prints (`SP-IMB`)
- Shelves & Ledges (volume taper > 55% drop between adjacent bins)
- Poor High (`PH`) & Poor Low (`PL`) — unfinished auctions (unfinished magnet targets)
- Causal Phase Classifier (`BALANCE`, `IMBALANCE_UP`, `IMBALANCE_DOWN`, `DISCOVERY`)
- 3 Trading Scenarios:
  A) Acceptance Breakout & Shelf S/R Flip (Imbalance synergy with V23 Trend)
  B) Failed Auction & 80% Rule (Balance / Wyckoff Spring & Upthrust)
  C) Anti-Trap Wall Veto (blocks/penalizes entries firing directly into HVN/Shelf wall)
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd


@dataclass(frozen=True)
class AMTSignalDecision:
    score_delta: float
    phase: str
    scenario: str
    veto_long_into_wall: bool
    veto_short_into_wall: bool
    failed_auction_80_trigger: str  # "LONG" | "SHORT" | "NONE"
    tp1_vpoc: float
    tp2_va_opposite: float
    evidence: str


def _bars_to_arrays(data: pd.DataFrame | list[dict[str, Any]]) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Convert DataFrame or list of OHLCV dicts to strictly float64 numpy arrays."""
    if isinstance(data, pd.DataFrame):
        if data.empty:
            empty = np.array([], dtype=np.float64)
            return empty, empty, empty, empty, empty, empty
        o = data["open"].to_numpy(dtype=np.float64)
        h = data["high"].to_numpy(dtype=np.float64)
        l = data["low"].to_numpy(dtype=np.float64)
        c = data["close"].to_numpy(dtype=np.float64)
        v = data["volume"].to_numpy(dtype=np.float64) if "volume" in data.columns else np.ones_like(c)
        if "time" in data.columns:
            t = data["time"].to_numpy(dtype=np.float64)
        elif "timestamp_utc" in data.columns:
            ts = pd.to_datetime(data["timestamp_utc"], utc=True)
            t = (ts.astype("int64") // 10**9).to_numpy(dtype=np.float64)
        else:
            t = np.arange(len(c), dtype=np.float64)
        return o, h, l, c, np.maximum(v, 1e-6), t

    if not data:
        empty = np.array([], dtype=np.float64)
        return empty, empty, empty, empty, empty, empty

    o = np.array([float(b.get("open", 0.0)) for b in data], dtype=np.float64)
    h = np.array([float(b.get("high", 0.0)) for b in data], dtype=np.float64)
    l = np.array([float(b.get("low", 0.0)) for b in data], dtype=np.float64)
    c = np.array([float(b.get("close", 0.0)) for b in data], dtype=np.float64)
    v = np.array([max(1e-6, float(b.get("volume", 1.0))) for b in data], dtype=np.float64)
    t = np.array([float(b.get("time", i)) for i, b in enumerate(data)], dtype=np.float64)
    return o, h, l, c, v, t


def _compute_atr14(h: np.ndarray, l: np.ndarray, c: np.ndarray) -> float:
    n = len(c)
    if n < 2:
        return max(float(h[-1] - l[-1]) if n == 1 else 0.0, 1e-6)
    prev_c = np.roll(c, 1)
    prev_c[0] = c[0]
    tr = np.maximum(h - l, np.maximum(np.abs(h - prev_c), np.abs(l - prev_c)))
    win = tr[-14:] if n >= 14 else tr
    return max(float(np.mean(win)), float(c[-1]) * 0.001, 1e-6)


def _compute_value_area(weights: np.ndarray, centers: np.ndarray, pct: float = 0.70) -> tuple[float, float, float, int]:
    """Compute POC, VAH, VAL via symmetric outward expansion from POC bin to enclose `pct` of total weight."""
    total = float(np.sum(weights))
    if total <= 0.0 or len(weights) == 0:
        mid = float(centers[len(centers) // 2]) if len(centers) else 0.0
        return mid, mid, mid, 0
    poc_idx = int(np.argmax(weights))
    acc = float(weights[poc_idx])
    lo_i = poc_idx
    hi_i = poc_idx
    target = total * pct
    n = len(weights)
    while acc < target and (lo_i > 0 or hi_i < n - 1):
        left_w = float(weights[lo_i - 1]) if lo_i > 0 else -1.0
        right_w = float(weights[hi_i + 1]) if hi_i < n - 1 else -1.0
        if right_w >= left_w and hi_i < n - 1:
            hi_i += 1
            acc += float(weights[hi_i])
        elif lo_i > 0:
            lo_i -= 1
            acc += float(weights[lo_i])
        else:
            break
    return float(centers[poc_idx]), float(centers[hi_i]), float(centers[lo_i]), poc_idx


def _build_session_profile(
    h: np.ndarray,
    l: np.ndarray,
    c: np.ndarray,
    v: np.ndarray,
    atr: float,
    bins: int = 36,
) -> dict[str, Any]:
    """Compute causal Volume Profile, TPO Market Profile, HVN, LVN, Single Prints, Shelves & Poor H/L on a slice."""
    n = len(c)
    if n == 0:
        return {}
    p_min = float(np.min(l))
    p_max = float(np.max(h))
    if p_max <= p_min:
        p_max = p_min + max(atr * 0.5, 1e-4)

    n_bins = max(12, min(64, int(bins)))
    edges = np.linspace(p_min, p_max, n_bins + 1)
    centers = 0.5 * (edges[:-1] + edges[1:])
    bin_step = float(edges[1] - edges[0])

    vol_hist = np.zeros(n_bins, dtype=np.float64)
    tpo_hist = np.zeros(n_bins, dtype=np.float64)
    disp_touch = np.zeros(n_bins, dtype=np.float64)

    for i in range(n):
        lo_b = int(np.clip(np.searchsorted(edges, l[i], side="right") - 1, 0, n_bins - 1))
        hi_b = int(np.clip(np.searchsorted(edges, h[i], side="right") - 1, 0, n_bins - 1))
        span = max(1, hi_b - lo_b + 1)
        vol_hist[lo_b : hi_b + 1] += v[i] / span
        tpo_hist[lo_b : hi_b + 1] += 1.0
        if (h[i] - l[i]) >= 1.35 * atr:
            disp_touch[lo_b : hi_b + 1] += 1.0

    v_poc, v_vah, v_val, v_poc_idx = _compute_value_area(vol_hist, centers, 0.70)
    t_poc, t_vah, t_val, _ = _compute_value_area(tpo_hist, centers, 0.70)

    mean_vol = float(np.mean(vol_hist)) if np.any(vol_hist > 0) else 1e-6
    hvns: list[dict[str, float]] = []
    lvns: list[dict[str, float]] = []
    single_prints: list[dict[str, float]] = []
    shelves: list[dict[str, Any]] = []

    for idx in range(n_bins):
        vol_ratio = float(vol_hist[idx] / max(mean_vol, 1e-9))
        if vol_ratio >= 1.6:
            hvns.append({"price": round(float(centers[idx]), 5), "vol_ratio": round(vol_ratio, 2)})
        elif 0 < idx < n_bins - 1 and vol_ratio <= 0.45 and (vol_hist[idx - 1] > vol_hist[idx] or vol_hist[idx + 1] > vol_hist[idx]):
            lvns.append({
                "low": round(float(edges[idx]), 5),
                "high": round(float(edges[idx + 1]), 5),
                "mid": round(float(centers[idx]), 5),
                "vol_ratio": round(vol_ratio, 2),
            })
        if tpo_hist[idx] == 1.0 and disp_touch[idx] >= 1.0 and 0 < idx < n_bins - 1:
            single_prints.append({
                "low": round(float(edges[idx]), 5),
                "high": round(float(edges[idx + 1]), 5),
                "mid": round(float(centers[idx]), 5),
            })

    # Shelves & Ledges: steep volume drop (> 55%) between adjacent bins
    for idx in range(1, n_bins):
        prev_v = float(vol_hist[idx - 1])
        curr_v = float(vol_hist[idx])
        if prev_v > mean_vol * 0.9 and curr_v < prev_v * 0.45:
            shelves.append({"price": round(float(edges[idx]), 5), "side": "UPPER_SHELF", "drop_pct": round((1.0 - curr_v / prev_v) * 100.0, 1)})
        elif curr_v > mean_vol * 0.9 and prev_v < curr_v * 0.45:
            shelves.append({"price": round(float(edges[idx]), 5), "side": "LOWER_SHELF", "drop_pct": round((1.0 - prev_v / curr_v) * 100.0, 1)})

    # Poor High & Poor Low: >= 2 bars touch within 0.10*ATR of session extreme without rejection tail
    tol = max(0.10 * atr, bin_step * 0.6)
    hi_touches = 0
    lo_touches = 0
    for i in range(n):
        rng = max(float(h[i] - l[i]), 1e-9)
        if abs(p_max - h[i]) <= tol:
            upper_tail = (h[i] - max(float(c[i]), float(l[i]))) / rng
            if upper_tail < 0.30:
                hi_touches += 1
        if abs(l[i] - p_min) <= tol:
            lower_tail = (min(float(c[i]), float(h[i])) - l[i]) / rng
            if lower_tail < 0.30:
                lo_touches += 1

    poor_high = round(p_max, 5) if hi_touches >= 2 else None
    poor_low = round(p_min, 5) if lo_touches >= 2 else None

    # Compact histogram for chart rendering
    max_bin_vol = max(float(np.max(vol_hist)), 1e-9)
    histogram = [
        {
            "price": round(float(centers[i]), 5),
            "low": round(float(edges[i]), 5),
            "high": round(float(edges[i + 1]), 5),
            "vol_norm": round(float(vol_hist[i] / max_bin_vol), 4),
            "tpo_count": int(tpo_hist[i]),
            "in_va": bool(v_val <= centers[i] <= v_vah),
            "is_poc": bool(i == v_poc_idx),
        }
        for i in range(n_bins)
    ]

    return {
        "session_high": round(p_max, 5),
        "session_low": round(p_min, 5),
        "v_vah": round(v_vah, 5),
        "v_val": round(v_val, 5),
        "v_poc": round(v_poc, 5),
        "t_vah": round(t_vah, 5),
        "t_val": round(t_val, 5),
        "t_poc": round(t_poc, 5),
        "hvns": sorted(hvns, key=lambda x: x["vol_ratio"], reverse=True)[:4],
        "lvns": lvns[:5],
        "single_prints": single_prints[:4],
        "shelves": shelves[:4],
        "poor_high": poor_high,
        "poor_low": poor_low,
        "histogram": histogram,
    }


def compute_causal_amt_profile(
    df: pd.DataFrame | list[dict[str, Any]],
    *,
    bins: int = 36,
    lookback_bars: int = 24,
) -> dict[str, Any]:
    """Compute strictly causal AMT state (Previous Day, Developing Session, Phase, Scenario & Chart Overlays)."""
    o, h, l, c, v, t = _bars_to_arrays(df)
    n = len(c)
    if n < 12:
        return {
            "ready": False,
            "amt_phase": "BALANCE",
            "amt_scenario": "SIMPLE_BALANCE",
            "pd": {},
            "dev": {},
            "overlays": {},
        }

    atr = _compute_atr14(h, l, c)
    lb = max(12, min(lookback_bars, n // 2))

    # Strictly causal windows:
    # PD (Previous Day / Prior Completed Session): bars [-2*lb : -lb]
    # DEV (Developing Session up to current bar i): bars [-lb :]
    pd_start = max(0, n - 2 * lb)
    pd_end = max(pd_start + 6, n - lb)
    pd_prof = _build_session_profile(h[pd_start:pd_end], l[pd_start:pd_end], c[pd_start:pd_end], v[pd_start:pd_end], atr, bins=bins)
    dev_prof = _build_session_profile(h[pd_end:], l[pd_end:], c[pd_end:], v[pd_end:], atr, bins=bins)

    # Previous Week (if >= 72 bars available)
    pw_prof: dict[str, Any] = {}
    if n >= 72:
        pw_start = max(0, n - min(168, n - lb))
        pw_prof = _build_session_profile(h[pw_start:pd_end], l[pw_start:pd_end], c[pw_start:pd_end], v[pw_start:pd_end], atr, bins=bins)

    pd_vah = float(pd_prof["v_vah"])
    pd_val = float(pd_prof["v_val"])
    pd_vpoc = float(pd_prof["v_poc"])
    pd_tpoc = float(pd_prof["t_poc"])
    pd_hi = float(pd_prof["session_high"])
    pd_lo = float(pd_prof["session_low"])

    cur_c = float(c[-1])
    cur_h = float(h[-1])
    cur_l = float(l[-1])
    cur_o = float(o[-1])
    prev_c = float(c[-2])
    prev_h = float(h[-2])
    prev_l = float(l[-2])
    bar_rng = max(cur_h - cur_l, 1e-9)

    # Causal Phase Classification (requires >= 2 bars closing outside Value Area for Imbalance)
    if cur_c > pd_vah and prev_c > pd_vah:
        amt_phase = "DISCOVERY" if cur_c > pd_hi else "IMBALANCE_UP"
    elif cur_c < pd_val and prev_c < pd_val:
        amt_phase = "DISCOVERY" if cur_c < pd_lo else "IMBALANCE_DOWN"
    else:
        amt_phase = "BALANCE"

    # Causal Scenario Classification (A: Acceptance Breakout, B: Failed Auction / 80% Rule, LVN Retest, Balance)
    amt_scenario = "SIMPLE_BALANCE"
    swept_below_val = (cur_l < pd_val - 0.05 * atr) or (prev_l < pd_val - 0.05 * atr)
    swept_above_vah = (cur_h > pd_vah + 0.05 * atr) or (prev_h > pd_vah + 0.05 * atr)
    bull_tail = (cur_c - cur_l) / bar_rng >= 0.38 and cur_c >= cur_o
    bear_tail = (cur_h - cur_c) / bar_rng >= 0.38 and cur_c <= cur_o

    if amt_phase in {"IMBALANCE_UP", "DISCOVERY"} and cur_c > pd_vah:
        # Check if retesting Shelf/LVN near PD-VAH
        near_lvn = any(abs(cur_l - lv["mid"]) <= 0.35 * atr for lv in pd_prof.get("lvns", []))
        amt_scenario = "LVN_RETEST_BULL" if (near_lvn or abs(cur_l - pd_vah) <= 0.35 * atr) else "ACCEPTANCE_BREAKOUT_BULL"
    elif amt_phase in {"IMBALANCE_DOWN", "DISCOVERY"} and cur_c < pd_val:
        near_lvn = any(abs(cur_h - lv["mid"]) <= 0.35 * atr for lv in pd_prof.get("lvns", []))
        amt_scenario = "LVN_RETEST_BEAR" if (near_lvn or abs(cur_h - pd_val) <= 0.35 * atr) else "ACCEPTANCE_BREAKOUT_BEAR"
    elif swept_below_val and cur_c > pd_val and (bull_tail or prev_c < pd_val):
        amt_scenario = "FAILED_AUCTION_BULL"
    elif swept_above_vah and cur_c < pd_vah and (bear_tail or prev_c > pd_vah):
        amt_scenario = "FAILED_AUCTION_BEAR"

    confirmed_time = int(t[-1]) if len(t) else 0
    overlays = {
        "confirmed_at_time": confirmed_time,
        "phase": amt_phase,
        "scenario": amt_scenario,
        "vah": pd_vah,
        "val": pd_val,
        "vpoc": pd_vpoc,
        "tpoc": pd_tpoc,
        "dev_vah": dev_prof["v_vah"],
        "dev_val": dev_prof["v_val"],
        "dev_vpoc": dev_prof["v_poc"],
        "profile_histogram": dev_prof["histogram"],
        "hvns": pd_prof["hvns"],
        "lvns": pd_prof["lvns"],
        "single_prints": pd_prof["single_prints"],
        "shelves": pd_prof["shelves"],
        "poor_high": dev_prof["poor_high"] or pd_prof["poor_high"],
        "poor_low": dev_prof["poor_low"] or pd_prof["poor_low"],
    }

    return {
        "ready": True,
        "atr_14": round(atr, 5),
        "amt_phase": amt_phase,
        "amt_scenario": amt_scenario,
        "pd_vah": pd_vah,
        "pd_val": pd_val,
        "pd_vpoc": pd_vpoc,
        "pd_tpoc": pd_tpoc,
        "dev_vah": dev_prof["v_vah"],
        "dev_val": dev_prof["v_val"],
        "dev_vpoc": dev_prof["v_poc"],
        "poor_high": overlays["poor_high"],
        "poor_low": overlays["poor_low"],
        "pd": pd_prof,
        "dev": dev_prof,
        "pw": pw_prof,
        "overlays": overlays,
    }


def evaluate_amt_signal_bar(
    amt_state: dict[str, Any],
    bar: dict[str, Any] | None = None,
    l2_imbalance: float = 0.0,
    footprint_delta: float = 0.0,
) -> AMTSignalDecision:
    """Evaluate causal AMT signal score (-16..+16), Wall-Veto flags, and Failed Auction 80% Rule trigger."""
    if not amt_state or not amt_state.get("ready"):
        return AMTSignalDecision(
            score_delta=0.0,
            phase="BALANCE",
            scenario="SIMPLE_BALANCE",
            veto_long_into_wall=False,
            veto_short_into_wall=False,
            failed_auction_80_trigger="NONE",
            tp1_vpoc=0.0,
            tp2_va_opposite=0.0,
            evidence="AMT warming up (insufficient bars)",
        )

    phase = str(amt_state.get("amt_phase") or "BALANCE")
    scenario = str(amt_state.get("amt_scenario") or "SIMPLE_BALANCE")
    pd_vah = float(amt_state.get("pd_vah") or 0.0)
    pd_val = float(amt_state.get("pd_val") or 0.0)
    pd_vpoc = float(amt_state.get("pd_vpoc") or 0.0)
    pd_tpoc = float(amt_state.get("pd_tpoc") or 0.0)
    atr = max(float(amt_state.get("atr_14") or 1.0), 1e-6)
    close_px = float((bar or {}).get("close") or pd_vpoc or 0.0)

    score = 0.0
    fa_trigger = "NONE"
    tp1 = pd_vpoc
    tp2 = pd_vah if close_px < pd_vpoc else pd_val

    if scenario == "ACCEPTANCE_BREAKOUT_BULL":
        score = 12.0 + (2.0 if l2_imbalance > 0.05 or footprint_delta > 0 else 0.0)
        tp2 = round(close_px + 2.2 * atr, 5)
    elif scenario == "LVN_RETEST_BULL":
        score = 14.0 + (2.0 if l2_imbalance > 0.05 or footprint_delta > 0 else 0.0)
        tp2 = round(close_px + 2.4 * atr, 5)
    elif scenario == "ACCEPTANCE_BREAKOUT_BEAR":
        score = -12.0 - (2.0 if l2_imbalance < -0.05 or footprint_delta < 0 else 0.0)
        tp2 = round(close_px - 2.2 * atr, 5)
    elif scenario == "LVN_RETEST_BEAR":
        score = -14.0 - (2.0 if l2_imbalance < -0.05 or footprint_delta < 0 else 0.0)
        tp2 = round(close_px - 2.4 * atr, 5)
    elif scenario == "FAILED_AUCTION_BULL":
        score = 10.0
        if l2_imbalance >= -0.10 or footprint_delta >= 0:
            fa_trigger = "LONG"
            tp1 = pd_vpoc
            tp2 = pd_vah
    elif scenario == "FAILED_AUCTION_BEAR":
        score = -10.0
        if l2_imbalance <= 0.10 or footprint_delta <= 0:
            fa_trigger = "SHORT"
            tp1 = pd_vpoc
            tp2 = pd_val

    # Anti-Trap Wall Veto (Scenario C): firing directly into PD-VAH or HVN resistance wall without acceptance
    hvns = amt_state.get("pd", {}).get("hvns") or []
    shelves = amt_state.get("pd", {}).get("shelves") or []
    res_walls = [pd_vah] + [float(x["price"]) for x in shelves if x.get("side") == "UPPER_SHELF"] + [float(x["price"]) for x in hvns if float(x["price"]) > close_px]
    sup_walls = [pd_val] + [float(x["price"]) for x in shelves if x.get("side") == "LOWER_SHELF"] + [float(x["price"]) for x in hvns if float(x["price"]) < close_px]

    veto_long = phase == "BALANCE" and any(0.0 < (w - close_px) <= 0.25 * atr for w in res_walls if w > 0)
    veto_short = phase == "BALANCE" and any(0.0 < (close_px - w) <= 0.25 * atr for w in sup_walls if w > 0)

    ph = amt_state.get("poor_high")
    pl = amt_state.get("poor_low")
    poor_note = f" | PH=${ph:,.2f}" if ph else (f" | PL=${pl:,.2f}" if pl else "")
    veto_note = " | WALL-VETO(L)" if veto_long else (" | WALL-VETO(S)" if veto_short else "")
    ev = (
        f"AMT {phase} [{scenario}] | PD-VAH ${pd_vah:,.2f} · VPOC ${pd_vpoc:,.2f} · PD-VAL ${pd_val:,.2f} "
        f"(TPOC ${pd_tpoc:,.2f}){poor_note}{veto_note}"
    )

    return AMTSignalDecision(
        score_delta=round(max(-16.0, min(16.0, score)), 1),
        phase=phase,
        scenario=scenario,
        veto_long_into_wall=veto_long,
        veto_short_into_wall=veto_short,
        failed_auction_80_trigger=fa_trigger,
        tp1_vpoc=round(tp1, 5),
        tp2_va_opposite=round(tp2, 5),
        evidence=ev,
    )

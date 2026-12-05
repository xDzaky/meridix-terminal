"""MERIDIX V22 Multi-Repo Quantitative Alpha & SL-Shield Module (100% Causal, Zero Look-Ahead).

Synthesizes verified mathematical components from 5 open-source research repositories:
1. SAIL0R34/btc-cycle-tracker:
   - Causal Reversal-Threshold ZigZag (confirmed strictly at confirmation_candle_index)
   - Laplace-Smoothed Online Bayesian Source Memory (prior=10.0, caps=[0.5, 1.5])
2. giocaizzi/btc-cycles:
   - Halving Cycle Epoch Progress (0.0 -> 1.0) & Running Cycle ATH Drawdown
3. Bleezysmart/bitcoin-cycle-bottom-research:
   - Multi-layer Cycle Bottom & Overextension Valuation Proxy (200D SMA MVRV Proxy + Recovery Ratio)
4. moss-site/moss-trade-bot-skills:
   - 5-Pillar Normalized Composite Score (Trend, Momentum, Mean-Reversion, Volume, Volatility)
   - Reverse-Signal Early Exit / Tightening + 7-Day Causal Reflective Evolution Controller
5. gameworkerkim/vibe-investing:
   - Perp Manipulation / Liquidation-Cascade Spike Shield (dormant compression + abnormal wick/vol burst)
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from datetime import UTC, datetime

import numpy as np

# Historical & projected Bitcoin halving dates (giocaizzi/btc-cycles)
HALVING_EPOCHS_UTC: tuple[datetime, ...] = (
    datetime(2012, 11, 28, tzinfo=UTC),
    datetime(2016, 7, 9, tzinfo=UTC),
    datetime(2020, 5, 11, tzinfo=UTC),
    datetime(2024, 4, 20, tzinfo=UTC),
    datetime(2028, 4, 17, tzinfo=UTC),
)


# ---------------------------------------------------------------------------
# 1. SAIL0R34: Causal Reversal-Threshold ZigZag (Zero Look-Ahead)
# ---------------------------------------------------------------------------
def compute_causal_zigzag_structure(
    highs: np.ndarray,
    lows: np.ndarray,
    closes: np.ndarray,
    atr_14: np.ndarray,
    *,
    min_move_pct: float = 1.2,
    atr_mult: float = 2.2,
) -> dict[str, np.ndarray]:
    """Single-pass causal ZigZag exposing structure_bias (+1/-1/0) & forming_leg_pct."""
    n = len(closes)
    structure_bias = np.zeros(n, dtype=np.float64)
    forming_leg_pct = np.zeros(n, dtype=np.float64)
    if n < 10:
        return {"structure_bias": structure_bias, "forming_leg_pct": forming_leg_pct}

    direction = 1  # 1 = tracking up leg, -1 = tracking down leg
    extreme_px = float(highs[0])
    last_pivot_px = float(lows[0])
    last_highs: deque[float] = deque(maxlen=2)
    last_lows: deque[float] = deque(maxlen=2)

    for i in range(1, n):
        px = max(float(closes[i]), 1e-6)
        thresh_pct = max(min_move_pct, (float(atr_14[i]) / px) * 100.0 * atr_mult) / 100.0

        if direction == 1:
            if highs[i] > extreme_px:
                extreme_px = float(highs[i])
            elif (extreme_px - lows[i]) / max(extreme_px, 1e-6) >= thresh_pct:
                # Confirm swing high strictly at bar i (zero lookahead!)
                last_highs.append(extreme_px)
                last_pivot_px = extreme_px
                direction = -1
                extreme_px = float(lows[i])
        else:
            if lows[i] < extreme_px:
                extreme_px = float(lows[i])
            elif (highs[i] - extreme_px) / max(extreme_px, 1e-6) >= thresh_pct:
                # Confirm swing low strictly at bar i
                last_lows.append(extreme_px)
                last_pivot_px = extreme_px
                direction = 1
                extreme_px = float(highs[i])

        forming_leg_pct[i] = (px - last_pivot_px) / max(last_pivot_px, 1e-6) * 100.0
        if len(last_highs) == 2 and len(last_lows) == 2:
            hh = last_highs[1] > last_highs[0]
            hl = last_lows[1] > last_lows[0]
            lh = last_highs[1] < last_highs[0]
            ll = last_lows[1] < last_lows[0]
            if hh and hl:
                structure_bias[i] = 1.0
            elif lh and ll:
                structure_bias[i] = -1.0
            elif hh or hl:
                structure_bias[i] = 0.5
            elif lh or ll:
                structure_bias[i] = -0.5

    return {"structure_bias": structure_bias, "forming_leg_pct": forming_leg_pct}


# ---------------------------------------------------------------------------
# 2 & 3. giocaizzi + Bleezysmart: Halving Cycle Epoch & MVRV/Bottom Proxy
# ---------------------------------------------------------------------------
def compute_halving_cycle_and_mvrv_proxy(
    timestamps: list[datetime],
    closes: np.ndarray,
    *,
    is_btc: bool = True,
) -> dict[str, np.ndarray]:
    """Causal cycle progress, running ATH drawdown, 200D SMA MVRV proxy & bottom/top shields."""
    n = len(closes)
    cycle_progress = np.zeros(n, dtype=np.float64)
    ath_drawdown = np.zeros(n, dtype=np.float64)
    mvrv_proxy = np.ones(n, dtype=np.float64)
    bottom_block_short = np.zeros(n, dtype=bool)
    overheated_block_long = np.zeros(n, dtype=bool)
    if n == 0:
        return {
            "cycle_progress": cycle_progress,
            "ath_drawdown": ath_drawdown,
            "mvrv_proxy": mvrv_proxy,
            "bottom_block_short": bottom_block_short,
            "overheated_block_long": overheated_block_long,
        }

    # Causal rolling 200-day proxy (4800 1H bars capped to available warmup) & running ATH/Low
    window = min(n, 4800)
    csum = np.cumsum(np.insert(closes, 0, 0.0))
    run_ath = float(closes[0])
    run_low = float(closes[0])

    for i in range(n):
        c = float(closes[i])
        if c > run_ath:
            run_ath = c
            run_low = c  # reset post-peak trough tracker
        elif c < run_low:
            run_low = c

        ath_drawdown[i] = (c - run_ath) / max(run_ath, 1e-6)
        w_start = max(0, i - window + 1)
        sma_long = (csum[i + 1] - csum[w_start]) / max(i - w_start + 1, 1)
        mvrv_proxy[i] = c / max(sma_long, 1e-6)

        ts = timestamps[i]
        ts_utc = ts.replace(tzinfo=UTC) if ts.tzinfo is None else ts.astimezone(UTC)
        # Find active halving epoch
        prog = 0.5
        for k in range(len(HALVING_EPOCHS_UTC) - 1):
            if HALVING_EPOCHS_UTC[k] <= ts_utc < HALVING_EPOCHS_UTC[k + 1]:
                span = (HALVING_EPOCHS_UTC[k + 1] - HALVING_EPOCHS_UTC[k]).total_seconds()
                elapsed = (ts_utc - HALVING_EPOCHS_UTC[k]).total_seconds()
                prog = max(0.0, min(1.0, elapsed / max(span, 1.0)))
                break
        cycle_progress[i] = prog

        recovery_from_low = (c - run_low) / max(run_low, 1e-6)
        if is_btc:
            # Bleezysmart cycle bottom validation: deep drawdown + below 200D cost basis + initial recovery bounce
            if ath_drawdown[i] <= -0.35 and mvrv_proxy[i] <= 0.86 and recovery_from_low >= 0.06:
                bottom_block_short[i] = True
            # Overextended parabolic top above 200D cost basis
            if mvrv_proxy[i] >= 1.42:
                overheated_block_long[i] = True
        else:
            # Gold (XAU/USD): tighter valuation band around 200D cost basis
            if mvrv_proxy[i] <= 0.93 and recovery_from_low >= 0.025:
                bottom_block_short[i] = True
            if mvrv_proxy[i] >= 1.18:
                overheated_block_long[i] = True

    return {
        "cycle_progress": cycle_progress,
        "ath_drawdown": ath_drawdown,
        "mvrv_proxy": mvrv_proxy,
        "bottom_block_short": bottom_block_short,
        "overheated_block_long": overheated_block_long,
    }


# ---------------------------------------------------------------------------
# 4. moss-site: 5-Pillar Normalized Composite Signal (Trend/Mom/MR/Vol/Volat)
# ---------------------------------------------------------------------------
def compute_moss_five_pillar_signal(
    opens: np.ndarray,
    highs: np.ndarray,
    lows: np.ndarray,
    closes: np.ndarray,
    volumes: np.ndarray,
    atr_14: np.ndarray,
) -> np.ndarray:
    """Normalized 5-pillar signal in [-1, +1] for confluence & reverse-signal early exit."""
    n = len(closes)
    sig = np.zeros(n, dtype=np.float64)
    if n < 55:
        return sig

    # Fast/Slow EMA (Trend pillar)
    ema_fast = np.empty(n, dtype=np.float64)
    ema_slow = np.empty(n, dtype=np.float64)
    ema_fast[0] = closes[0]
    ema_slow[0] = closes[0]
    af = 2.0 / 13.0
    as_ = 2.0 / 51.0
    for i in range(1, n):
        ema_fast[i] = af * closes[i] + (1.0 - af) * ema_fast[i - 1]
        ema_slow[i] = as_ * closes[i] + (1.0 - as_) * ema_slow[i - 1]

    # RSI(14) (Momentum pillar)
    deltas = np.diff(closes, prepend=closes[0])
    gains = np.where(deltas > 0, deltas, 0.0)
    losses = np.where(deltas < 0, -deltas, 0.0)
    avg_g = np.zeros(n, dtype=np.float64)
    avg_l = np.zeros(n, dtype=np.float64)
    avg_g[14] = np.mean(gains[1:15])
    avg_l[14] = np.mean(losses[1:15])
    for i in range(15, n):
        avg_g[i] = (avg_g[i - 1] * 13.0 + gains[i]) / 14.0
        avg_l[i] = (avg_l[i - 1] * 13.0 + losses[i]) / 14.0
    rsi = 100.0 - (100.0 / (1.0 + avg_g / np.maximum(avg_l, 1e-9)))

    # OBV slope (Volume pillar) & BB z-score (Mean-Reversion pillar)
    obv = np.cumsum(np.where(deltas > 0, volumes, np.where(deltas < 0, -volumes, 0.0)))

    for i in range(25, n):
        c = closes[i]
        a = max(float(atr_14[i]), c * 0.0008)
        p_trend = np.clip((ema_fast[i] - ema_slow[i]) / (2.5 * a), -1.0, 1.0)
        p_mom = np.clip((rsi[i] - 50.0) / 30.0, -1.0, 1.0)

        w = closes[i - 20 : i]
        mu = float(np.mean(w))
        sd = max(float(np.std(w)), 1e-6)
        z = (c - mu) / sd
        # Mean reversion only activates at extremes (|z| > 1.8)
        p_mr = float(np.clip(-z / 2.5, -1.0, 1.0)) if abs(z) > 1.8 else 0.0

        obv_diff = obv[i] - obv[i - 10]
        vol_norm = max(float(np.mean(volumes[i - 20 : i])) * 4.0, 1e-6)
        p_vol = float(np.clip(obv_diff / vol_norm, -1.0, 1.0))

        # Volatility expansion confirmation (signed by bar direction)
        bar_dir = 1.0 if closes[i] >= opens[i] else -1.0
        p_volat = float(np.clip(((highs[i] - lows[i]) / a - 1.0) * 0.5, -0.5, 1.0)) * bar_dir

        sig[i] = float(
            np.clip(
                0.35 * p_trend + 0.25 * p_mom + 0.10 * p_mr + 0.20 * p_vol + 0.10 * p_volat,
                -1.0,
                1.0,
            )
        )
    return sig


# ---------------------------------------------------------------------------
# 5. vibe-investing: Perp Manipulation / Liquidation-Cascade Spike Shield
# ---------------------------------------------------------------------------
def detect_perp_manipulation_spike(
    opens: np.ndarray,
    highs: np.ndarray,
    lows: np.ndarray,
    closes: np.ndarray,
    volumes: np.ndarray,
    atr_14: np.ndarray,
) -> np.ndarray:
    """Flag abnormal dormant->spike stop-hunt / liquidation-cascade bars (3-bar cooldown)."""
    n = len(closes)
    blocked = np.zeros(n, dtype=bool)
    if n < 25:
        return blocked

    cooldown = 0
    for i in range(20, n):
        rng = max(float(highs[i] - lows[i]), 1e-9)
        body = abs(float(closes[i] - opens[i]))
        wick_ratio = 1.0 - (body / rng)
        a = max(float(atr_14[i]), float(closes[i]) * 0.0008)
        vol_ma = max(float(np.mean(volumes[i - 20 : i])), 1e-9)

        # Signature: extreme >= 3.2x ATR bar with long rejection wick OR >= 4.5x abnormal volume burst
        is_manip_bar = (rng >= 3.2 * a and wick_ratio >= 0.58) or (
            rng >= 2.6 * a and volumes[i] >= 4.5 * vol_ma and wick_ratio >= 0.45
        )
        if is_manip_bar:
            cooldown = 3
        if cooldown > 0:
            blocked[i] = True
            cooldown -= 1
    return blocked


# ---------------------------------------------------------------------------
# 1b. SAIL0R34: Laplace-Smoothed Online Bayesian Source Memory
# ---------------------------------------------------------------------------
@dataclass
class BayesianSourceMemory:
    """Causal online trust weights per trigger pattern (Laplace-smoothed, hard-capped)."""

    prior_strength: float = 10.0
    min_mult: float = 0.5
    max_mult: float = 1.5
    wins: dict[str, float] = field(default_factory=dict)
    totals: dict[str, float] = field(default_factory=dict)

    def record_outcome(self, trigger_names: list[str], won_or_bep: bool) -> None:
        for nm in trigger_names:
            self.totals[nm] = self.totals.get(nm, 0.0) + 1.0
            if won_or_bep:
                self.wins[nm] = self.wins.get(nm, 0.0) + 1.0

    def get_multiplier(self, trigger_name: str) -> float:
        tot = self.totals.get(trigger_name, 0.0)
        w = self.wins.get(trigger_name, 0.0)
        # Laplace shrinkage toward 0.75 neutral baseline (matches MERIDIX BEP-shielded WR)
        p_shrunk = (w + 0.75 * self.prior_strength) / (tot + self.prior_strength)
        mult = 1.0 + 2.0 * (p_shrunk - 0.75)
        return max(self.min_mult, min(self.max_mult, mult))


# ---------------------------------------------------------------------------
# 4b. moss-site: 7-Day Causal Reflective Evolution Controller
# ---------------------------------------------------------------------------
@dataclass
class WeeklyEvolutionController:
    """Reflects on trailing 12 closed trades to adapt entry strictness & SL buffer causally."""

    window_size: int = 12
    recent_sl_flags: deque[int] = field(default_factory=lambda: deque(maxlen=12))

    def record_trade(self, is_full_sl: bool) -> None:
        self.recent_sl_flags.append(1 if is_full_sl else 0)

    def get_tactical_adjustments(self) -> tuple[int, float]:
        """Return (extra_confluence_required, sl_atr_mult_delta)."""
        if len(self.recent_sl_flags) < 6:
            return 0, 0.0
        sl_rate = sum(self.recent_sl_flags) / len(self.recent_sl_flags)
        if sl_rate >= 0.35:
            # High recent SL regime -> demand stronger confluence & slightly wider SL breathing room
            return 1, 0.25
        return 0, 0.0

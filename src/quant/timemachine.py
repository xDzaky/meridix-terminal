"""Time Machine: 10,000x Empirical Block-Bootstrap Monte Carlo Pre-Trade Simulator (`src/quant/timemachine.py`).

Adapted from `jakeschincariol/day-trader-skill` (`trader-timemachine`) for two-sided (Long & Short)
XAU/USD and BTC/USDT trading with deterministic seeding and volatility-clustering block bootstrap.
"""

from __future__ import annotations

import hashlib

import numpy as np

from src.core.schemas import AssetSymbol, OHLCVBar, SignalDirection, TimeMachineOdds


def _deterministic_seed(
    asset: AssetSymbol,
    bar_ts_iso: str,
    entry: float,
    sl: float,
    tp1: float,
) -> int:
    digest = hashlib.sha256(
        f"{asset.value}|{bar_ts_iso}|{entry:.4f}|{sl:.4f}|{tp1:.4f}".encode()
    ).hexdigest()
    return int(digest[:8], 16)


def run_timemachine_simulation(
    *,
    asset: AssetSymbol,
    bars: list[OHLCVBar],
    direction: SignalDirection,
    entry_price: float,
    stop_loss: float,
    take_profit_1: float,
    horizon_bars: int = 32,
    iterations: int = 10_000,
    block_size: int = 4,
) -> TimeMachineOdds | None:
    """Run N=10,000 empirical block-bootstrap paths to estimate P(TP1 first), P(SL first), and E[R]."""
    if direction == SignalDirection.NEUTRAL or len(bars) < 20:
        return None

    risk_dist = abs(entry_price - stop_loss)
    if risk_dist <= 1e-9:
        return None

    side = 1.0 if direction in (SignalDirection.BUY, SignalDirection.STRONG_BUY) else -1.0
    closes = np.array([b.close for b in bars], dtype=np.float64)
    opens = np.array([b.open for b in bars], dtype=np.float64)
    highs = np.array([b.high for b in bars], dtype=np.float64)
    lows = np.array([b.low for b in bars], dtype=np.float64)

    # Strictly causal empirical bar returns and intrabar high/low excursions
    log_rets = np.diff(np.log(np.maximum(closes, 1e-9)))
    hi_excursion = np.maximum((highs[1:] - opens[1:]) / np.maximum(opens[1:], 1e-9), 0.0)
    lo_excursion = np.maximum((opens[1:] - lows[1:]) / np.maximum(opens[1:], 1e-9), 0.0)

    n_hist = len(log_rets)
    if n_hist < block_size + 2:
        return None

    seed = _deterministic_seed(
        asset=asset,
        bar_ts_iso=bars[-1].timestamp_utc.isoformat(),
        entry=entry_price,
        sl=stop_loss,
        tp1=take_profit_1,
    )
    rng = np.random.default_rng(seed)

    n_blocks = int(np.ceil(horizon_bars / block_size))
    max_start = n_hist - block_size
    starts = rng.integers(0, max_start + 1, size=(iterations, n_blocks))
    offsets = np.arange(block_size, dtype=np.int64)
    idx_mat = (starts[:, :, None] + offsets[None, None, :]).reshape(iterations, n_blocks * block_size)[
        :, :horizon_bars
    ]

    sampled_rets = log_rets[idx_mat]
    sampled_hi = hi_excursion[idx_mat]
    sampled_lo = lo_excursion[idx_mat]

    # Cumulative price paths: P_0 = entry_price, P_j = entry_price * exp(sum_{1..j} r_k)
    cum_rets = np.cumsum(sampled_rets, axis=1)
    close_paths = entry_price * np.exp(cum_rets)

    open_paths = np.empty_like(close_paths)
    open_paths[:, 0] = entry_price
    open_paths[:, 1:] = close_paths[:, :-1]

    high_paths = np.maximum(open_paths * (1.0 + sampled_hi), np.maximum(open_paths, close_paths))
    low_paths = np.minimum(open_paths * (1.0 - sampled_lo), np.minimum(open_paths, close_paths))

    if side > 0:
        tp_hits = high_paths >= take_profit_1
        sl_hits = low_paths <= stop_loss
    else:
        tp_hits = low_paths <= take_profit_1
        sl_hits = high_paths >= stop_loss

    any_tp = tp_hits.any(axis=1)
    any_sl = sl_hits.any(axis=1)

    first_tp = np.where(any_tp, np.argmax(tp_hits, axis=1), horizon_bars + 1)
    first_sl = np.where(any_sl, np.argmax(sl_hits, axis=1), horizon_bars + 1)

    # Conservative tie-breaker: if both hit in the same bar, assume SL hit first
    sl_first_mask = any_sl & (first_sl <= first_tp)
    tp_first_mask = any_tp & (first_tp < first_sl)

    tp_r = abs(take_profit_1 - entry_price) / risk_dist
    open_r = side * (close_paths[:, -1] - entry_price) / risk_dist

    path_r = np.where(tp_first_mask, tp_r, np.where(sl_first_mask, -1.0, open_r))

    prob_tp = float(np.mean(tp_first_mask))
    prob_sl = float(np.mean(sl_first_mask))
    prob_open = float(np.clip(1.0 - prob_tp - prob_sl, 0.0, 1.0))
    exp_r = float(np.mean(path_r))

    if exp_r > 0.05 and prob_sl <= 0.55:
        verdict = "POSITIVE_EDGE"
    elif exp_r < 0.0 or prob_sl > 0.55:
        verdict = "NEGATIVE_EDGE"
    else:
        verdict = "COIN_FLIP"

    return TimeMachineOdds(
        iterations=iterations,
        seed=seed,
        horizon_bars=horizon_bars,
        prob_tp1_first=round(prob_tp, 4),
        prob_sl_first=round(prob_sl, 4),
        prob_still_open=round(prob_open, 4),
        expected_r=round(exp_r, 4),
        verdict=verdict,
    )

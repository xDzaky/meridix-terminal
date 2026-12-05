"""Unit tests for MERIDIX V22 Multi-Repo Causal Cycle-Alpha & SL-Shield module."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import numpy as np

from src.quant.cycle_alpha_v22 import (
    BayesianSourceMemory,
    WeeklyEvolutionController,
    compute_causal_zigzag_structure,
    compute_halving_cycle_and_mvrv_proxy,
    compute_moss_five_pillar_signal,
    detect_perp_manipulation_spike,
)


def test_causal_zigzag_has_zero_lookahead() -> None:
    rng = np.random.default_rng(42)
    closes = 50000.0 + np.cumsum(rng.normal(0.0, 250.0, size=120))
    highs = closes + 180.0
    lows = closes - 180.0
    atr_14 = np.full(120, 300.0)

    full = compute_causal_zigzag_structure(highs, lows, closes, atr_14)
    prefix = compute_causal_zigzag_structure(highs[:80], lows[:80], closes[:80], atr_14[:80])
    # Exact bit-for-bit causal equality on prefix[:80]
    assert np.allclose(full["structure_bias"][:80], prefix["structure_bias"])
    assert np.allclose(full["forming_leg_pct"][:80], prefix["forming_leg_pct"])


def test_halving_cycle_and_mvrv_bottom_shield() -> None:
    t0 = datetime(2026, 1, 1, tzinfo=UTC)
    ts = [t0 + timedelta(hours=i) for i in range(400)]
    # Peak at 100k, crash to 50k (-50% drawdown), bounce +10% to 55k -> bottom_block_short triggers
    closes = np.concatenate(
        [
            np.linspace(90000.0, 100000.0, 100),
            np.linspace(100000.0, 50000.0, 200),
            np.linspace(50000.0, 56000.0, 100),
        ]
    )
    res = compute_halving_cycle_and_mvrv_proxy(ts, closes, is_btc=True)
    assert 0.40 <= res["cycle_progress"][0] <= 0.50
    assert bool(res["bottom_block_short"][-1]) is True


def test_moss_five_pillar_and_perp_manipulation_shield() -> None:
    n = 80
    closes = np.linspace(50000.0, 54000.0, n)
    opens = closes - 20.0
    highs = closes + 40.0
    lows = opens - 30.0
    volumes = np.full(n, 100.0)
    atr_14 = np.full(n, 100.0)

    sig = compute_moss_five_pillar_signal(opens, highs, lows, closes, volumes, atr_14)
    assert sig[-1] > 0.25

    # Inject abnormal 4x ATR manipulation spike bar with long upper wick at bar 60
    highs[60] = closes[60] + 450.0
    volumes[60] = 600.0
    blocked = detect_perp_manipulation_spike(opens, highs, lows, closes, volumes, atr_14)
    assert bool(blocked[60]) is True
    assert bool(blocked[62]) is True
    assert bool(blocked[63]) is False


def test_bayesian_source_memory_and_weekly_evolution() -> None:
    mem = BayesianSourceMemory(prior_strength=10.0)
    assert abs(mem.get_multiplier("PATTERN_A") - 1.0) < 1e-9
    for _ in range(10):
        mem.record_outcome(["PATTERN_A"], won_or_bep=False)
    assert mem.get_multiplier("PATTERN_A") < 0.72  # Decays below skip threshold!

    evo = WeeklyEvolutionController(window_size=12)
    for _ in range(6):
        evo.record_trade(is_full_sl=True)
    extra_conf, sl_delta = evo.get_tactical_adjustments()
    assert extra_conf == 1 and sl_delta > 0.0

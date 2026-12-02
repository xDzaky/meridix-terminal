"""6-Gate Real-Money Certification Suite (`src/backtest/certification.py`).

Implements PRD v5 Section 4.1:
- G1: Real Data + Full Friction (spread, fee, BTC 8h funding, XAU overnight swap, worst-case SL fill)
- G2: 2x Cost & Slippage Stress Test (PF > 1.15 & Net Return > 0)
- G3: +-15% Parameter Perturbation Stability (min PF > 1.05 across perturbed runs)
- G4: Out-of-Sample Quality (PF >= 1.25, Expectancy >= +0.15R, Max DD <= 15%, Trades >= 60)
- G5: 10,000x Monte Carlo Trade-Order Reshuffle (95th Percentile Max DD < 22%)
- G6: Live Alpha-Decay & CUSUM Drift Watchdog armed
"""

from __future__ import annotations

import numpy as np

from src.analytics.drift_watchdog import LiveDriftWatchdog
from src.core.schemas import CertificationReport


def monte_carlo_reshuffle_max_dd_95th(
    trade_r_multiples: list[float],
    risk_pct_per_trade: float = 1.0,
    iterations: int = 10_000,
    seed: int = 20260501,
) -> float:
    """10,000x deterministic bootstrap reshuffle of trade R-multiples -> 95th percentile Max DD %."""
    n = len(trade_r_multiples)
    if n < 5:
        return 0.0
    r_arr = np.array(trade_r_multiples, dtype=np.float64)
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, n, size=(iterations, n))
    sampled_rets = r_arr[idx] * (risk_pct_per_trade / 100.0)
    # Vectorized compounding equity curves across all 10,000 paths
    eq = np.cumprod(np.maximum(1.0 + sampled_rets, 0.01), axis=1)
    peaks = np.maximum.accumulate(eq, axis=1)
    dds = (peaks - eq) / np.maximum(peaks, 1e-6) * 100.0
    max_dds = np.max(dds, axis=1)
    return round(float(np.percentile(max_dds, 95)), 2)


def evaluate_six_gate_certification(
    asset: str,
    real_data_verified: bool,
    oos_trades: int,
    oos_profit_factor: float,
    oos_expectancy_r: float,
    oos_max_dd_pct: float,
    stress_2x_cost_pf: float,
    stress_2x_cost_return_pct: float,
    param_perturbation_min_pf: float,
    trade_r_multiples: list[float],
    risk_pct_per_trade: float = 1.0,
) -> CertificationReport:
    """Evaluate all 6 Real-Money Certification Gates (G1..G6) and issue final verdict."""
    mc_95_dd = monte_carlo_reshuffle_max_dd_95th(
        trade_r_multiples=trade_r_multiples,
        risk_pct_per_trade=risk_pct_per_trade,
        iterations=10_000,
    )

    # Verify G6 Live Drift Watchdog initializes cleanly against OOS baseline
    std_r = float(np.std(trade_r_multiples, ddof=1)) if len(trade_r_multiples) > 2 else 1.1
    watchdog = LiveDriftWatchdog(
        baseline_expectancy_r=max(oos_expectancy_r, 0.05),
        baseline_std_r=max(std_r, 0.35),
        base_risk_pct=risk_pct_per_trade,
    )
    g6_ok = watchdog.evaluate().recommended_risk_pct == risk_pct_per_trade

    gates = {
        "G1_real_data_full_friction": bool(real_data_verified),
        "G2_2x_cost_stress": bool(stress_2x_cost_pf > 1.15 and stress_2x_cost_return_pct > 0.0),
        "G3_param_stability_15pct": bool(param_perturbation_min_pf >= 1.05),
        "G4_oos_quality": bool(
            oos_profit_factor >= 1.25
            and oos_expectancy_r >= 0.15
            and oos_max_dd_pct <= 15.0
            and oos_trades >= 60
        ),
        "G5_mc_10k_dd_resilience": bool(mc_95_dd < 22.0),
        "G6_live_drift_watchdog": bool(g6_ok),
    }

    passed_all = all(gates.values())
    if passed_all:
        verdict = "CERTIFIED_FOR_LIVE"
    elif not gates["G3_param_stability_15pct"] or not gates["G2_2x_cost_stress"]:
        verdict = "REJECTED_OVERFIT"
    else:
        verdict = "NEEDS_CALIBRATION"

    return CertificationReport(
        asset=asset,
        passed_all_gates=passed_all,
        gate_results=gates,
        oos_profit_factor=round(oos_profit_factor, 2),
        oos_expectancy_r=round(oos_expectancy_r, 3),
        stress_2x_cost_pf=round(stress_2x_cost_pf, 2),
        param_perturbation_min_pf=round(param_perturbation_min_pf, 2),
        mc_95th_max_dd_pct=mc_95_dd,
        live_ready_verdict=verdict,
    )

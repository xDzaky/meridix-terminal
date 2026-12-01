"""Diagnostic Factor Ablation & Per-Factor RankIC Auditor (`src/backtest/diagnostics.py`).

Implements Audit Plan v2 Section 4.5:
- Computes Spearman RankIC_k(H) for H in {4, 12, 24} bars across every factor k.
- Flags sign-inversion risks (`RankIC < -0.02`) as `INVERSION_WARNING`.
"""

from __future__ import annotations

import numpy as np
from scipy.stats import spearmanr

from src.core.schemas import FactorDiagnosticItem


def _safe_spearman(x: list[float], y: list[float]) -> float:
    if len(x) < 15 or len(x) != len(y):
        return 0.0
    xa = np.asarray(x, dtype=np.float64)
    ya = np.asarray(y, dtype=np.float64)
    if np.std(xa) < 1e-12 or np.std(ya) < 1e-12:
        return 0.0
    res = spearmanr(xa, ya)
    val = float(res.statistic)
    return 0.0 if np.isnan(val) else round(val, 4)


def run_factor_ablation_diagnostics(
    factor_history: dict[str, list[float]],
    aligned_closes: list[float],
) -> list[FactorDiagnosticItem]:
    """Evaluate per-factor forward predictive power (H=4, 12, 24 bars)."""
    n = len(aligned_closes)
    if n < 30:
        return []

    closes = np.asarray(aligned_closes, dtype=np.float64)
    fwd_log_rets: dict[int, list[float]] = {}
    for h in (4, 12, 24):
        if n > h:
            fwd_log_rets[h] = list(np.log(np.maximum(closes[h:], 1e-9) / np.maximum(closes[:-h], 1e-9)))
        else:
            fwd_log_rets[h] = []

    results: list[FactorDiagnosticItem] = []
    for name, series in factor_history.items():
        if len(series) != n:
            continue
        ic4 = _safe_spearman(series[:-4], fwd_log_rets[4]) if len(fwd_log_rets[4]) >= 15 else 0.0
        ic12 = _safe_spearman(series[:-12], fwd_log_rets[12]) if len(fwd_log_rets[12]) >= 15 else 0.0
        ic24 = _safe_spearman(series[:-24], fwd_log_rets[24]) if len(fwd_log_rets[24]) >= 15 else 0.0

        if ic12 < -0.02:
            status = "INVERSION_WARNING"
        elif ic12 > 0.02:
            status = "CONSTRUCTIVE"
        else:
            status = "NEUTRAL"

        results.append(
            FactorDiagnosticItem(
                factor=name,
                rank_ic_4=ic4,
                rank_ic_12=ic12,
                rank_ic_24=ic24,
                status=status,
            )
        )
    return results

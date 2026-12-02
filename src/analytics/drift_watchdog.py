"""Live 6-12 Month Alpha-Decay & CUSUM Drift Watchdog (`src/analytics/drift_watchdog.py`).

Implements PRD v5 Section 4.1 (Gate G6):
- Tracks rolling 30-trade live expectancy and one-sided downward Page-Hinkley / CUSUM statistic.
- If live performance degrades > 2 sigma below OOS backtest baseline:
  1. Auto-throttles risk per trade to 0.25%
  2. Emits critical Telegram alert payload
  3. Schedules Walk-Forward Re-Calibration (never panic-stops or martingales).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class DriftStatus:
    drift_detected: bool
    rolling_n: int
    rolling_expectancy_r: float
    baseline_expectancy_r: float
    z_score: float
    cusum_stat: float
    recommended_risk_pct: float
    recalibration_scheduled: bool
    alert_message: str | None = None


class LiveDriftWatchdog:
    """Monitors 6-12 month live trade outcomes against OOS backtest expectancy baseline."""

    def __init__(
        self,
        baseline_expectancy_r: float = 0.20,
        baseline_std_r: float = 1.10,
        window: int = 30,
        base_risk_pct: float = 1.0,
        throttled_risk_pct: float = 0.25,
        cusum_threshold: float = 5.0,
    ) -> None:
        self.baseline_expectancy_r = baseline_expectancy_r
        self.baseline_std_r = max(baseline_std_r, 0.25)
        self.window = window
        self.base_risk_pct = base_risk_pct
        self.throttled_risk_pct = throttled_risk_pct
        self.cusum_threshold = cusum_threshold
        self._r_history: list[float] = []
        self._cusum_neg: float = 0.0

    def record_trade_r(self, realized_r: float) -> DriftStatus:
        """Record a closed live trade R-multiple and evaluate alpha-decay / CUSUM drift."""
        self._r_history.append(float(realized_r))
        # Downward CUSUM with 0.25*sigma slack
        slack = 0.25 * self.baseline_std_r
        diff = (self.baseline_expectancy_r - float(realized_r)) - slack
        self._cusum_neg = max(0.0, self._cusum_neg + diff)
        return self.evaluate()

    def evaluate(self) -> DriftStatus:
        recent = self._r_history[-self.window :]
        n = len(recent)
        if n < 10:
            return DriftStatus(
                drift_detected=False,
                rolling_n=n,
                rolling_expectancy_r=round(float(np.mean(recent)), 3) if n else 0.0,
                baseline_expectancy_r=self.baseline_expectancy_r,
                z_score=0.0,
                cusum_stat=round(self._cusum_neg, 3),
                recommended_risk_pct=self.base_risk_pct,
                recalibration_scheduled=False,
                alert_message=None,
            )

        mean_r = float(np.mean(recent))
        se = float(self.baseline_std_r / np.sqrt(float(n)))
        z_score = float((mean_r - self.baseline_expectancy_r) / max(se, 1e-6))
        drift = bool((z_score < -2.0) or (self._cusum_neg >= self.cusum_threshold))

        alert = None
        if drift:
            alert = (
                f"ALPHA DECAY ALERT: Rolling {n}-trade expectancy={mean_r:+.3f}R "
                f"(z={z_score:.2f}, CUSUM={self._cusum_neg:.2f}). "
                f"Risk auto-throttled to {self.throttled_risk_pct:.2f}% and Walk-Forward re-calibration scheduled."
            )

        return DriftStatus(
            drift_detected=drift,
            rolling_n=n,
            rolling_expectancy_r=round(mean_r, 3),
            baseline_expectancy_r=self.baseline_expectancy_r,
            z_score=round(z_score, 2),
            cusum_stat=round(self._cusum_neg, 3),
            recommended_risk_pct=self.throttled_risk_pct if drift else self.base_risk_pct,
            recalibration_scheduled=drift,
            alert_message=alert,
        )

"""Autonomous Multi-Year Survival Guardrails (`src/live/autonomous_guard.py`).

Implements PRD v6 Section 5:
1. Tiered Automatic Circuit Breakers:
   - Daily DD <= -2.0%: halt new entries until next UTC day 00:00
   - Weekly DD <= -5.0%: halt new entries until next Monday 00:00 UTC + weekly autopsy alert
   - Monthly DD <= -10.0%: activate `AUTO_PAUSE_SAFE_MODE` (requires manual `/resume`)
2. High-Water Mark Compounding & Drawdown De-Risking (`> 4%` DD from HWM cuts risk to `0.5%` until new HWM)
3. Portfolio Cross-Asset Simultaneous Risk Cap (`<= 2.0%` combined across XAU + BTC)
4. Champion-Challenger Monthly Self-Calibration Promotion Gate (only promotes if all 6 cert gates pass
   AND Challenger OOS PF > Champion OOS PF AND Challenger Max DD <= Champion Max DD).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from src.core.schemas import CertificationReport


@dataclass(frozen=True)
class GuardDecision:
    allowed: bool
    mode: str  # "ACTIVE" | "DAILY_CIRCUIT_BREAKER" | "WEEKLY_CIRCUIT_BREAKER" | "AUTO_PAUSE_SAFE_MODE" | "CROSS_ASSET_CAP"
    effective_risk_pct: float
    hwm_derisk_active: bool
    daily_dd_pct: float
    weekly_dd_pct: float
    monthly_dd_pct: float
    hwm_dd_pct: float
    alert_message: str | None = None


class AutonomousSurvivalGuard:
    """Multi-year 24/7 portfolio protection & Champion-Challenger governance."""

    def __init__(
        self,
        initial_equity_usd: float,
        base_risk_pct: float = 1.0,
        max_combined_risk_pct: float = 2.0,
    ) -> None:
        self.equity_usd = float(initial_equity_usd)
        self.hwm_equity_usd = float(initial_equity_usd)
        self.base_risk_pct = float(base_risk_pct)
        self.max_combined_risk_pct = float(max_combined_risk_pct)
        self.safe_mode_paused: bool = False

        self._day_key: str | None = None
        self._day_start_eq: float = float(initial_equity_usd)
        self._week_key: str | None = None
        self._week_start_eq: float = float(initial_equity_usd)
        self._month_key: str | None = None
        self._month_start_eq: float = float(initial_equity_usd)
        self._active_asset_risk: dict[str, float] = {}

    def _roll_periods(self, ts: datetime) -> None:
        ref = ts.astimezone(UTC) if ts.tzinfo else ts.replace(tzinfo=UTC)
        dk = ref.strftime("%Y-%m-%d")
        iso = ref.isocalendar()
        wk = f"{iso.year}-W{iso.week:02d}"
        mk = ref.strftime("%Y-%m")
        if self._day_key != dk:
            self._day_key = dk
            self._day_start_eq = self.equity_usd
        if self._week_key != wk:
            self._week_key = wk
            self._week_start_eq = self.equity_usd
        if self._month_key != mk:
            self._month_key = mk
            self._month_start_eq = self.equity_usd

    def update_equity(self, new_equity_usd: float, timestamp_utc: datetime) -> None:
        self._roll_periods(timestamp_utc)
        self.equity_usd = max(1.0, float(new_equity_usd))
        if self.equity_usd > self.hwm_equity_usd:
            self.hwm_equity_usd = self.equity_usd

    def set_open_risk(self, asset: str, risk_pct: float) -> None:
        if risk_pct <= 0.0:
            self._active_asset_risk.pop(asset, None)
        else:
            self._active_asset_risk[asset] = float(risk_pct)

    def manual_resume(self) -> None:
        self.safe_mode_paused = False
        self._month_start_eq = self.equity_usd
        self._week_start_eq = self.equity_usd
        self._day_start_eq = self.equity_usd

    def evaluate_entry(self, asset: str, timestamp_utc: datetime) -> GuardDecision:
        self._roll_periods(timestamp_utc)
        d_dd = max(0.0, (self._day_start_eq - self.equity_usd) / max(self._day_start_eq, 1e-6) * 100.0)
        w_dd = max(0.0, (self._week_start_eq - self.equity_usd) / max(self._week_start_eq, 1e-6) * 100.0)
        m_dd = max(0.0, (self._month_start_eq - self.equity_usd) / max(self._month_start_eq, 1e-6) * 100.0)
        hwm_dd = max(0.0, (self.hwm_equity_usd - self.equity_usd) / max(self.hwm_equity_usd, 1e-6) * 100.0)
        derisk = hwm_dd > 4.0

        # 1. Monthly -10% -> AUTO_PAUSE_SAFE_MODE
        if self.safe_mode_paused or m_dd >= 10.0:
            self.safe_mode_paused = True
            return GuardDecision(
                allowed=False,
                mode="AUTO_PAUSE_SAFE_MODE",
                effective_risk_pct=0.0,
                hwm_derisk_active=derisk,
                daily_dd_pct=round(d_dd, 2),
                weekly_dd_pct=round(w_dd, 2),
                monthly_dd_pct=round(m_dd, 2),
                hwm_dd_pct=round(hwm_dd, 2),
                alert_message=f"MONTHLY DD {m_dd:.2f}% >= 10.0%: AUTO_PAUSE_SAFE_MODE active. Audit & send /resume.",
            )

        # 2. Weekly -5% -> Halt until Monday 00:00 UTC
        if w_dd >= 5.0:
            return GuardDecision(
                allowed=False,
                mode="WEEKLY_CIRCUIT_BREAKER",
                effective_risk_pct=0.0,
                hwm_derisk_active=derisk,
                daily_dd_pct=round(d_dd, 2),
                weekly_dd_pct=round(w_dd, 2),
                monthly_dd_pct=round(m_dd, 2),
                hwm_dd_pct=round(hwm_dd, 2),
                alert_message=f"WEEKLY DD {w_dd:.2f}% >= 5.0%: New entries paused until Monday 00:00 UTC.",
            )

        # 3. Daily -2% -> Halt until 00:00 UTC tomorrow
        if d_dd >= 2.0:
            return GuardDecision(
                allowed=False,
                mode="DAILY_CIRCUIT_BREAKER",
                effective_risk_pct=0.0,
                hwm_derisk_active=derisk,
                daily_dd_pct=round(d_dd, 2),
                weekly_dd_pct=round(w_dd, 2),
                monthly_dd_pct=round(m_dd, 2),
                hwm_dd_pct=round(hwm_dd, 2),
                alert_message=f"DAILY DD {d_dd:.2f}% >= 2.0%: New entries paused until 00:00 UTC.",
            )

        # 4. High-Water Mark De-Risking (> 4% DD from HWM -> 0.5% risk)
        eff_risk = min(self.base_risk_pct, 0.50) if derisk else self.base_risk_pct

        # 5. Cross-Asset Simultaneous Risk Cap (<= 2.0% total across XAU + BTC)
        other_risk = sum(r for a, r in self._active_asset_risk.items() if a != asset)
        if other_risk + eff_risk > self.max_combined_risk_pct + 1e-9:
            return GuardDecision(
                allowed=False,
                mode="CROSS_ASSET_CAP",
                effective_risk_pct=0.0,
                hwm_derisk_active=derisk,
                daily_dd_pct=round(d_dd, 2),
                weekly_dd_pct=round(w_dd, 2),
                monthly_dd_pct=round(m_dd, 2),
                hwm_dd_pct=round(hwm_dd, 2),
                alert_message=f"Cross-asset open risk {other_risk:.2f}% + {eff_risk:.2f}% > cap {self.max_combined_risk_pct:.2f}%.",
            )

        return GuardDecision(
            allowed=True,
            mode="ACTIVE",
            effective_risk_pct=round(eff_risk, 3),
            hwm_derisk_active=derisk,
            daily_dd_pct=round(d_dd, 2),
            weekly_dd_pct=round(w_dd, 2),
            monthly_dd_pct=round(m_dd, 2),
            hwm_dd_pct=round(hwm_dd, 2),
            alert_message=None,
        )

    @staticmethod
    def should_promote_challenger(
        champion: CertificationReport,
        challenger: CertificationReport,
    ) -> tuple[bool, str]:
        """Champion-Challenger Monthly Self-Calibration Gate (PRD v6 Section 5 #2)."""
        if not challenger.passed_all_gates:
            return False, f"Challenger failed 6-Gate Certification ({challenger.live_ready_verdict}). Keeping Champion."
        if challenger.oos_profit_factor <= champion.oos_profit_factor:
            return (
                False,
                f"Challenger PF ({challenger.oos_profit_factor:.2f}) <= Champion PF ({champion.oos_profit_factor:.2f}). Keeping Champion.",
            )
        if challenger.mc_95th_max_dd_pct > champion.mc_95th_max_dd_pct:
            return (
                False,
                f"Challenger MC95 DD ({challenger.mc_95th_max_dd_pct:.2f}%) > Champion ({champion.mc_95th_max_dd_pct:.2f}%). Keeping Champion.",
            )
        return (
            True,
            f"PROMOTED Challenger: PF {champion.oos_profit_factor:.2f}->{challenger.oos_profit_factor:.2f}, MC95 DD {champion.mc_95th_max_dd_pct:.2f}%->{challenger.mc_95th_max_dd_pct:.2f}%.",
        )

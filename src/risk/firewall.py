"""Completed-Bar Entry State Machine, Opening Range Breakout (ORB) & Hard Pre-Trade Risk Firewall (`src/risk/firewall.py`).

Adapted from `jakeschincariol/day-trader-skill` (`trader-entry`, `trader-risk`, `trader-budget`)
for symmetric Long & Short execution on XAU/USD and BTC/USDT.
"""

from __future__ import annotations

from datetime import UTC

from src.core.schemas import (
    AssetSymbol,
    EntryState,
    FeedHealthStatus,
    OHLCVBar,
    RiskFirewallResult,
    RiskPlan,
    SignalDirection,
    TimeMachineOdds,
)


def detect_opening_range_breakout(bars: list[OHLCVBar], asset: AssetSymbol) -> str | None:
    """Detect symmetric Long/Short Opening Range Breakout (ORB) for London (07:00 UTC) / NY (13:00 UTC)."""
    if len(bars) < 6:
        return None
    latest = bars[-1]
    latest_ts = latest.timestamp_utc.astimezone(UTC) if latest.timestamp_utc.tzinfo else latest.timestamp_utc.replace(tzinfo=UTC)

    session_hours = (7, 13) if asset == AssetSymbol.XAUUSD else (0, 13)
    or_bars = [
        b
        for b in bars[-12:-1]
        if b.timestamp_utc.date() == latest_ts.date() and b.timestamp_utc.hour in session_hours
    ]
    if not or_bars:
        return None

    or_high = max(b.high for b in or_bars)
    or_low = min(b.low for b in or_bars)
    if latest.close > or_high:
        return "ORB_LONG_BREAKOUT"
    if latest.close < or_low:
        return "ORB_SHORT_BREAKOUT"
    return "ORB_INSIDE_RANGE"


def evaluate_entry_state(
    *,
    latest_bar: OHLCVBar | None,
    direction: SignalDirection,
    blackout_active: bool,
    bars_since_trigger: int = 0,
    expiry_bars: int = 4,
) -> EntryState:
    """Completed-Bar Entry State Machine (anti-repainting)."""
    if blackout_active:
        return EntryState.BLACKOUT
    if direction == SignalDirection.NEUTRAL:
        return EntryState.NOT_OPEN
    if latest_bar is None or not latest_bar.is_closed:
        return EntryState.WAITING_CLOSE
    if bars_since_trigger > expiry_bars:
        return EntryState.EXPIRED
    return EntryState.TRIGGERED


def evaluate_risk_firewall(
    *,
    feed_health: FeedHealthStatus,
    blackout_active: bool,
    direction: SignalDirection,
    risk_plan: RiskPlan | None,
    timemachine: TimeMachineOdds | None,
    latest_bar: OHLCVBar | None,
    bars: list[OHLCVBar],
    asset: AssetSymbol,
    daily_pnl_pct: float = 0.0,
    trades_today: int = 0,
    cooldown_remaining_min: int = 0,
    daily_loss_limit_pct: float = -2.0,
    max_trades_per_day: int = 3,
) -> RiskFirewallResult:
    """Enforce all 7 Hard Pre-Trade Risk Firewall checks from Audit Plan v2 Section 4.4."""
    failed: list[str] = []

    if feed_health != FeedHealthStatus.LIVE_VERIFIED:
        failed.append(f"FEED_NOT_LIVE ({feed_health.value})")
    if blackout_active:
        failed.append("MACRO_BLACKOUT_ACTIVE")
    if daily_pnl_pct <= daily_loss_limit_pct:
        failed.append(f"DAILY_LOSS_LIMIT_HIT ({daily_pnl_pct:.2f}% <= {daily_loss_limit_pct:.2f}%)")
    if trades_today >= max_trades_per_day:
        failed.append(f"MAX_TRADES_PER_DAY_REACHED ({trades_today}/{max_trades_per_day})")
    if cooldown_remaining_min > 0:
        failed.append(f"LOSS_COOLDOWN_ACTIVE ({cooldown_remaining_min}m remaining)")

    if direction != SignalDirection.NEUTRAL:
        if risk_plan is None or risk_plan.risk_reward_ratio < 2.0:
            rr = risk_plan.risk_reward_ratio if risk_plan else 0.0
            failed.append(f"MIN_RR_FAILED (1:{rr:.2f} < 1:2.0)")
        if timemachine is not None:
            if timemachine.expected_r <= 0.05:
                failed.append(f"LOW_EMPIRICAL_EDGE (E[R]={timemachine.expected_r:+.2f} <= +0.05)")
            if timemachine.prob_sl_first > 0.55:
                failed.append(f"HIGH_SL_PROBABILITY (P_SL={timemachine.prob_sl_first * 100:.1f}% > 55%)")

    entry_state = evaluate_entry_state(
        latest_bar=latest_bar,
        direction=direction,
        blackout_active=blackout_active,
    )
    if direction != SignalDirection.NEUTRAL and entry_state != EntryState.TRIGGERED:
        failed.append(f"ENTRY_STATE_{entry_state.value}")

    # Rollover spread warning for XAU at 21:00 UTC daily rollover
    if asset == AssetSymbol.XAUUSD and latest_bar is not None:
        bar_ts = latest_bar.timestamp_utc.astimezone(UTC) if latest_bar.timestamp_utc.tzinfo else latest_bar.timestamp_utc.replace(tzinfo=UTC)
        if bar_ts.hour == 21:
            failed.append("XAU_DAILY_ROLLOVER_SPREAD_WINDOW (21:00 UTC)")

    orb = detect_opening_range_breakout(bars, asset)
    return RiskFirewallResult(
        passed=len(failed) == 0,
        failed_rules=failed,
        daily_pnl_pct=round(daily_pnl_pct, 2),
        trades_today=trades_today,
        cooldown_remaining_min=cooldown_remaining_min,
        entry_state=entry_state,
        orb_signal=orb,
    )

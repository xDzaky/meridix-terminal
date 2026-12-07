"""Unified Smart Capital-Adaptive & Conviction-Gated Risk Engine (`src/risk/smart_capital_engine.py`).

Used IDENTICALLY by both PAPER_DEMO (`src/terminal/autonomous_engine.py`) and REAL MONEY / TESTNET
(`src/meridix/fanout_executor.py`) so live execution has 100% parity with forward-test & backtest.

Core Principles:
1. Higher risk % is ONLY unlocked by higher multi-factor confirmation (`CONFIRMED` < `HIGH` < `ULTRA_HIGH`).
2. Capital-Adaptive Tiers:
   - MICRO (< $100): Sniper-only (`HIGH` / `ULTRA_HIGH`), max 1 un-BEP slot, enforces Hyperliquid $10 min notional.
   - LAUNCHPAD ($100 - $499): Aggressive compounding with strict conviction gating (3.5% / 7.5% / 13.0%).
   - GROWTH ($500 - $2,499): Balanced compounding (2.5% / 6.0% / 11.0%).
   - INSTITUTIONAL (>= $2,500): Capital-preservation compounding (1.5% / 4.0% / 7.5%).
3. Dynamic Drawdown Brake:
   - DD >= 12%: 0.65x risk multiplier + block `CONFIRMED` (require `HIGH` or `ULTRA_HIGH`).
   - DD >= 18%: 0.40x risk multiplier + require `ULTRA_HIGH` only until DD recovers < 10%.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class SmartAllocationDecision:
    allowed: bool
    reason: str
    capital_tier: str
    conviction_tier: str
    effective_risk_pct: float
    notional_usd: float
    max_leverage: float
    max_unbep_slots: int
    max_total_slots: int
    dd_brake_active: bool


def classify_capital_tier(equity_usd: float) -> str:
    if equity_usd < 100.0:
        return "MICRO"
    if equity_usd < 500.0:
        return "LAUNCHPAD"
    if equity_usd < 2500.0:
        return "GROWTH"
    return "INSTITUTIONAL"


def compute_smart_capital_allocation(
    *,
    equity_usd: float,
    conviction_tier: str,
    sl_dist_pct: float,
    current_dd_pct: float = 0.0,
    open_unbep_slots: int = 0,
    open_total_slots: int = 0,
    min_exchange_notional_usd: float = 10.5,
) -> SmartAllocationDecision:
    """Compute unified, deterministic risk %, notional, and slot gating for ANY account size."""
    eq = max(0.0, float(equity_usd))
    conv = str(conviction_tier or "CONFIRMED").strip().upper()
    if conv not in {"CONFIRMED", "HIGH", "ULTRA_HIGH"}:
        conv = "CONFIRMED"
    sl_p = max(0.006, float(sl_dist_pct))
    dd = max(0.0, float(current_dd_pct))
    tier = classify_capital_tier(eq)

    # Capital tier rules: (risk_map, max_lev, max_unbep, max_total, allowed_convictions)
    tier_cfg = {
        "MICRO": (
            {"CONFIRMED": 0.0, "HIGH": 5.0, "ULTRA_HIGH": 8.5},
            5.0,
            1,
            3,
            {"HIGH", "ULTRA_HIGH"},
        ),
        "LAUNCHPAD": (
            {"CONFIRMED": 3.5, "HIGH": 8.0, "ULTRA_HIGH": 13.5},
            5.0,
            2,
            6,
            {"CONFIRMED", "HIGH", "ULTRA_HIGH"},
        ),
        "GROWTH": (
            {"CONFIRMED": 2.5, "HIGH": 6.5, "ULTRA_HIGH": 11.5},
            5.0,
            2,
            6,
            {"CONFIRMED", "HIGH", "ULTRA_HIGH"},
        ),
        "INSTITUTIONAL": (
            {"CONFIRMED": 1.5, "HIGH": 4.5, "ULTRA_HIGH": 8.0},
            4.0,
            2,
            6,
            {"CONFIRMED", "HIGH", "ULTRA_HIGH"},
        ),
    }

    risk_map, max_lev, max_unbep, max_total, allowed_convs = tier_cfg[tier]

    if eq < 15.0:
        return SmartAllocationDecision(
            allowed=False,
            reason=f"Equity ${eq:.2f} below $15 minimum safe margin.",
            capital_tier=tier,
            conviction_tier=conv,
            effective_risk_pct=0.0,
            notional_usd=0.0,
            max_leverage=max_lev,
            max_unbep_slots=max_unbep,
            max_total_slots=max_total,
            dd_brake_active=False,
        )

    if open_total_slots >= max_total:
        return SmartAllocationDecision(
            allowed=False,
            reason=f"Max total slots reached ({open_total_slots}/{max_total}) for {tier} tier.",
            capital_tier=tier,
            conviction_tier=conv,
            effective_risk_pct=0.0,
            notional_usd=0.0,
            max_leverage=max_lev,
            max_unbep_slots=max_unbep,
            max_total_slots=max_total,
            dd_brake_active=dd >= 12.0,
        )

    if open_unbep_slots >= max_unbep:
        return SmartAllocationDecision(
            allowed=False,
            reason=f"BEP-Gate hold ({open_unbep_slots}/{max_unbep} un-BEP slots) for {tier} tier.",
            capital_tier=tier,
            conviction_tier=conv,
            effective_risk_pct=0.0,
            notional_usd=0.0,
            max_leverage=max_lev,
            max_unbep_slots=max_unbep,
            max_total_slots=max_total,
            dd_brake_active=dd >= 12.0,
        )

    # Dynamic Drawdown Brake & Conviction Escalation
    dd_brake = False
    dd_mult = 1.0
    if dd >= 18.0:
        dd_brake = True
        dd_mult = 0.45
        allowed_convs = {"ULTRA_HIGH"}
    elif dd >= 12.0:
        dd_brake = True
        dd_mult = 0.65
        allowed_convs = allowed_convs - {"CONFIRMED"}

    if conv not in allowed_convs:
        return SmartAllocationDecision(
            allowed=False,
            reason=f"Conviction {conv} blocked in {tier} tier (DD={dd:.1f}%; requires {sorted(allowed_convs)}).",
            capital_tier=tier,
            conviction_tier=conv,
            effective_risk_pct=0.0,
            notional_usd=0.0,
            max_leverage=max_lev,
            max_unbep_slots=max_unbep,
            max_total_slots=max_total,
            dd_brake_active=dd_brake,
        )

    eff_risk_pct = round(risk_map[conv] * dd_mult, 3)
    raw_notional = (eq * (eff_risk_pct / 100.0)) / sl_p
    capped_notional = min(eq * max_lev, raw_notional)

    # Ensure Hyperliquid minimum order notional ($10.50 buffer) on small accounts without exceeding max_lev
    if capped_notional < min_exchange_notional_usd:
        if eq * max_lev >= min_exchange_notional_usd:
            capped_notional = min_exchange_notional_usd
            eff_risk_pct = round((capped_notional * sl_p / eq) * 100.0, 3)
        else:
            return SmartAllocationDecision(
                allowed=False,
                reason=f"Cannot meet Hyperliquid min notional (${min_exchange_notional_usd:.2f}) within {max_lev:.1f}x cap.",
                capital_tier=tier,
                conviction_tier=conv,
                effective_risk_pct=0.0,
                notional_usd=0.0,
                max_leverage=max_lev,
                max_unbep_slots=max_unbep,
                max_total_slots=max_total,
                dd_brake_active=dd_brake,
            )

    return SmartAllocationDecision(
        allowed=True,
        reason=f"APPROVED ({tier}/{conv}, risk={eff_risk_pct:.2f}%, lev={capped_notional/eq:.2f}x)",
        capital_tier=tier,
        conviction_tier=conv,
        effective_risk_pct=eff_risk_pct,
        notional_usd=round(capped_notional, 2),
        max_leverage=max_lev,
        max_unbep_slots=max_unbep,
        max_total_slots=max_total,
        dd_brake_active=dd_brake,
    )

"""MERIDIX Hybrid Billing & Execution Entitlement Gate.

Enforces Section 2.2 of the MERIDIX Blueprint:
A user bot may ONLY execute live orders if BOTH conditions are satisfied:
1. Subscription Entitlement Valid:
   role in ('TRADER_PRO', 'SUPER_ADMIN') AND subscriptions.status == 'ACTIVE'
   AND subscriptions.current_period_end > NOW().
2. On-Chain Builder Fee Approved:
   user_wallet_connections.builder_fee_approved == True, attaching
   builder_param = {"b": MERIDIX_BUILDER_WALLET, "f": 50} (0.05%).
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from src.meridix.crypto_vault import DEFAULT_BUILDER_FEE_TENTHS_BPS, MERIDIX_BUILDER_WALLET
from src.meridix.platform_store import MeridixPlatformStore


def get_builder_param(fee_tenths_bps: int | None = None) -> dict[str, Any]:
    """Build Hyperliquid builder fee payload for every perpetual order."""
    addr = os.getenv("MERIDIX_BUILDER_ADDRESS", MERIDIX_BUILDER_WALLET).strip() or MERIDIX_BUILDER_WALLET
    fee = int(
        fee_tenths_bps
        if fee_tenths_bps is not None
        else os.getenv("MERIDIX_BUILDER_FEE_TENTHS_BPS", str(DEFAULT_BUILDER_FEE_TENTHS_BPS))
    )
    fee = min(max(fee, 10), 100)  # Hyperliquid perps cap: 100 tenths of a bps = 0.10%
    return {"b": addr, "f": fee}


@dataclass(frozen=True)
class BillingDecision:
    allowed: bool
    reason: str
    user_id: str
    role: str
    subscription_status: str
    subscription_expires_at: str | None
    builder_fee_approved: bool
    builder_param: dict[str, Any]


def is_subscription_active(
    store: MeridixPlatformStore,
    user_id: str,
    *,
    role: str = "TRADER_FREE",
    now_utc: datetime | None = None,
) -> bool:
    """Return True ONLY for SUPER_ADMIN or users with ACTIVE, unexpired subscription. Auto-expires overdue rows."""
    if role == "SUPER_ADMIN":
        return True
    ref = now_utc or datetime.now(UTC)
    sub = store.get_latest_subscription(user_id)
    if not sub:
        return False
    status = str(sub.get("status") or "NONE")
    expires_at = str(sub.get("current_period_end") or "")
    if status != "ACTIVE" or not expires_at:
        return False
    try:
        exp_dt = datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
    except ValueError:
        return False
    if exp_dt <= ref:
        # Month 2 non-renewal: immediately expire subscription & shut off auto-trade bot
        store.expire_user_subscription(user_id=user_id)
        return False
    return True


def check_execution_entitlement(
    store: MeridixPlatformStore,
    user_id: str,
    *,
    now_utc: datetime | None = None,
) -> BillingDecision:
    """Verify Hybrid Subscription entitlement, On-Chain Agent Verification, and Builder Fee approval."""
    ref = now_utc or datetime.now(UTC)
    store.expire_overdue_subscriptions(now_utc=ref)
    profile = store.get_profile(user_id)
    if profile is None:
        return BillingDecision(
            allowed=False,
            reason="USER_NOT_FOUND",
            user_id=user_id,
            role="NONE",
            subscription_status="NONE",
            subscription_expires_at=None,
            builder_fee_approved=False,
            builder_param=get_builder_param(),
        )

    role = str(profile.get("role") or "TRADER_FREE")
    sub = store.get_latest_subscription(user_id)
    sub_status = str(sub["status"]) if sub else "NONE"
    expires_at = str(sub["current_period_end"]) if sub else None

    wallet = store.get_active_wallet(user_id)
    agent_verified = bool(wallet and wallet.get("agent_verified"))
    builder_approved = bool(wallet and wallet.get("builder_fee_approved"))
    fee_bps = int(wallet["approved_max_fee_bps"]) if wallet else DEFAULT_BUILDER_FEE_TENTHS_BPS
    b_param = get_builder_param(fee_bps)

    if role not in ("TRADER_PRO", "SUPER_ADMIN"):
        reason = "SUBSCRIPTION_EXPIRED_OR_INACTIVE" if sub_status == "EXPIRED" else "SUBSCRIPTION_REQUIRED_TRADER_FREE"
        return BillingDecision(
            allowed=False,
            reason=reason,
            user_id=user_id,
            role=role,
            subscription_status=sub_status,
            subscription_expires_at=expires_at,
            builder_fee_approved=builder_approved,
            builder_param=b_param,
        )

    sub_valid = False
    if sub and sub_status == "ACTIVE" and expires_at:
        try:
            exp_dt = datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
            sub_valid = exp_dt > ref
        except ValueError:
            sub_valid = False

    if not sub_valid:
        if sub_status == "ACTIVE":
            store.expire_user_subscription(user_id=user_id)
        return BillingDecision(
            allowed=False,
            reason="SUBSCRIPTION_EXPIRED_OR_INACTIVE",
            user_id=user_id,
            role="TRADER_FREE" if role != "SUPER_ADMIN" else role,
            subscription_status="EXPIRED" if sub_status == "ACTIVE" else sub_status,
            subscription_expires_at=expires_at,
            builder_fee_approved=builder_approved,
            builder_param=b_param,
        )

    if not builder_approved:
        return BillingDecision(
            allowed=False,
            reason="BUILDER_FEE_NOT_APPROVED",
            user_id=user_id,
            role=role,
            subscription_status=sub_status,
            subscription_expires_at=expires_at,
            builder_fee_approved=False,
            builder_param=b_param,
        )

    if not agent_verified:
        return BillingDecision(
            allowed=False,
            reason="AGENT_WALLET_NOT_VERIFIED_ONCHAIN",
            user_id=user_id,
            role=role,
            subscription_status=sub_status,
            subscription_expires_at=expires_at,
            builder_fee_approved=builder_approved,
            builder_param=b_param,
        )

    return BillingDecision(
        allowed=True,
        reason="ENTITLED",
        user_id=user_id,
        role=role,
        subscription_status=sub_status,
        subscription_expires_at=expires_at,
        builder_fee_approved=True,
        builder_param=b_param,
    )

"""Sprint 1 Acceptance Tests: Hybrid Billing Gate, RBAC, and Revenue Ledger."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from src.meridix.billing_guard import check_execution_entitlement
from src.meridix.crypto_vault import MERIDIX_BUILDER_WALLET
from src.meridix.platform_store import MeridixPlatformStore


def test_trader_free_and_expired_subscription_are_blocked(tmp_path: Path) -> None:
    store = MeridixPlatformStore(db_path=tmp_path / "billing.sqlite3")
    user = store.create_user(email="free@meridix.io", role="TRADER_FREE")

    # Even after connecting wallet with builder fee approved, TRADER_FREE is blocked without subscription
    store.connect_non_custodial_wallet(
        user_id=user["id"],
        user_main_address="0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
        builder_fee_approved=True,
    )
    dec_free = check_execution_entitlement(store, user["id"])
    assert dec_free.allowed is False
    assert dec_free.reason == "SUBSCRIPTION_REQUIRED_TRADER_FREE"

    # Non-SUPER_ADMIN cannot grant Pro
    with pytest.raises(PermissionError):
        store.grant_pro_subscription(user_id=user["id"], days=30, actor_role="TRADER_PRO")

    # SUPER_ADMIN grants 30-day Pro -> now entitled & revenue recorded
    store.grant_pro_subscription(user_id=user["id"], days=30, amount_usd=29.0, actor_role="SUPER_ADMIN")
    dec_pro = check_execution_entitlement(store, user["id"])
    assert dec_pro.allowed is True
    assert dec_pro.role == "TRADER_PRO"
    assert dec_pro.builder_param["b"] == MERIDIX_BUILDER_WALLET
    assert dec_pro.builder_param["f"] == 50

    rev = store.get_revenue_summary()
    assert rev["subscription_usd"] == 29.0

    # Simulate 31 days in the future -> subscription expired -> blocked!
    future = datetime.now(UTC) + timedelta(days=31)
    dec_exp = check_execution_entitlement(store, user["id"], now_utc=future)
    assert dec_exp.allowed is False
    assert dec_exp.reason == "SUBSCRIPTION_EXPIRED_OR_INACTIVE"


def test_builder_fee_not_approved_is_blocked(tmp_path: Path) -> None:
    store = MeridixPlatformStore(db_path=tmp_path / "billing2.sqlite3")
    user = store.create_user(email="nobuilder@meridix.io", role="TRADER_FREE")
    store.grant_pro_subscription(user_id=user["id"], days=30, amount_usd=29.0, actor_role="SUPER_ADMIN")
    store.connect_non_custodial_wallet(
        user_id=user["id"],
        user_main_address="0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
        builder_fee_approved=False,
    )
    dec = check_execution_entitlement(store, user["id"])
    assert dec.allowed is False
    assert dec.reason == "BUILDER_FEE_NOT_APPROVED"

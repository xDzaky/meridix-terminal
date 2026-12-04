"""Tests for MERIDIX Non-Custodial Vault, RBAC Store, Fan-Out Error Isolation, and Kill-Switch."""

from __future__ import annotations

from pathlib import Path

import pytest
from cryptography.exceptions import InvalidTag

from src.meridix.crypto_vault import MERIDIX_BUILDER_WALLET, decrypt_agent_key, encrypt_agent_key
from src.meridix.fanout_executor import dispatch_signal_fanout
from src.meridix.platform_store import MeridixPlatformStore


def test_aes_256_gcm_vault_roundtrip_and_tamper_rejection() -> None:
    secret = "0x" + "ab" * 32
    token = encrypt_agent_key(secret, master_secret="unit-test-master")
    assert secret not in token
    assert decrypt_agent_key(token, master_secret="unit-test-master") == secret
    with pytest.raises(InvalidTag):
        decrypt_agent_key(token, master_secret="wrong-master")


def test_multi_user_non_custodial_fanout_isolation_and_kill_switch(tmp_path: Path) -> None:
    store = MeridixPlatformStore(db_path=tmp_path / "meridix.sqlite3")

    # Two separate users (beda user = beda wallet)
    u_a = store.create_user(email="alice@example.com", role="TRADER_FREE")
    u_b = store.create_user(email="bob@example.com", role="TRADER_FREE")

    conn_a = store.connect_non_custodial_wallet(
        user_id=u_a["id"],
        user_main_address="0x1111111111111111111111111111111111111111",
        builder_fee_approved=True,
    )
    conn_b = store.connect_non_custodial_wallet(
        user_id=u_b["id"],
        user_main_address="0x2222222222222222222222222222222222222222",
        builder_fee_approved=True,
    )
    assert conn_a["builder_wallet"] == MERIDIX_BUILDER_WALLET
    assert conn_a["agent_public_address"] != conn_b["agent_public_address"]

    # Grant Pro subscriptions to both Alice & Bob via SUPER_ADMIN (Hybrid Billing Gate)
    store.grant_pro_subscription(user_id=u_a["id"], days=30, amount_usd=29.0, actor_role="SUPER_ADMIN")
    store.grant_pro_subscription(user_id=u_b["id"], days=30, amount_usd=29.0, actor_role="SUPER_ADMIN")

    store.update_bot_config(user_id=u_a["id"], bot_enabled=True, risk_per_trade_pct=5.0, max_leverage=10)
    store.update_bot_config(user_id=u_b["id"], bot_enabled=True, risk_per_trade_pct=5.0, max_leverage=10)

    # Error isolation: Alice has $5 (insufficient margin), Bob has $2,000 -> Bob MUST still execute!
    equities = {u_a["id"]: 5.0, u_b["id"]: 2000.0}
    results = dispatch_signal_fanout(
        store,
        asset="BTC/USDT",
        side="LONG",
        entry_price=60000.0,
        stop_loss=59000.0,
        equity_lookup=lambda uid: equities.get(uid, 0.0),
    )
    by_user = {r.user_id: r for r in results}
    assert by_user[u_a["id"]].status == "ISOLATED_ERROR"
    assert by_user[u_b["id"]].status == "EXECUTED"
    assert by_user[u_b["id"]].builder_fee_usd > 0.0

    # Non-SUPER_ADMIN cannot toggle kill-switch
    with pytest.raises(PermissionError):
        store.set_global_kill_switch(active=True, actor_role="TRADER_PRO")

    # SUPER_ADMIN activates Global Emergency Kill-Switch -> all fan-out blocked
    store.set_global_kill_switch(active=True, reason="Testnet emergency drill", actor_role="SUPER_ADMIN")
    halted = dispatch_signal_fanout(
        store,
        asset="BTC/USDT",
        side="LONG",
        entry_price=60000.0,
        stop_loss=59000.0,
        equity_lookup=lambda uid: equities.get(uid, 0.0),
    )
    assert len(halted) == 1
    assert halted[0].status == "BLOCKED_KILL_SWITCH"

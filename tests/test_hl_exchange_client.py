"""Unit & integration tests for Official Hyperliquid L1 Exchange Broadcaster & 11-Asset Whitelist."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from src.meridix.fanout_executor import dispatch_signal_fanout
from src.meridix.hl_exchange_client import (
    DEFAULT_BUILDER_ADDRESS,
    close_partial_ioc,
    modify_or_replace_sl,
    place_marketable_entry_with_builder,
    place_trigger_sl_order,
    set_isolated_leverage,
)
from src.meridix.hl_perps_guards import (
    ALLOWED_TRADING_ASSETS,
    CORE_TRADING_ASSETS,
    DYNAMIC_SUPER_TREND_ASSETS,
    enforce_asset_whitelist,
)
from src.meridix.platform_store import MeridixPlatformStore

TEST_AGENT_KEY = "0x" + "11" * 32
TEST_VAULT_KEY = "meridix-test-vault-master-key-32bytes-ok"


def _make_mock_poster(captured: list[tuple[str, dict[str, Any]]], oid_start: int = 7001):
    counter = {"n": oid_start}

    def _post(url: str, payload: dict[str, Any]) -> dict[str, Any]:
        captured.append((url, payload))
        oid = counter["n"]
        counter["n"] += 1
        return {"status": "ok", "response": {"type": "order", "data": {"statuses": [{"filled": {"oid": oid}}]}}}

    return _post


def test_hyperliquid_entry_builder_and_reduce_only_sl_payloads(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MERIDIX_ENABLE_MAINNET_LIVE", raising=False)
    captured: list[tuple[str, dict[str, Any]]] = []
    poster = _make_mock_poster(captured)

    # 1. Isolated leverage
    lev_res = set_isolated_leverage(TEST_AGENT_KEY, 0, 5, is_cross=False, testnet=True, transport_post=poster)
    assert lev_res["payload"]["action"] == {"type": "updateLeverage", "asset": 0, "isCross": False, "leverage": 5}
    assert set(lev_res["payload"]["signature"].keys()) == {"r", "s", "v"}

    # 2. Entry IOC with Builder Fee (0xdefB...089F, f=100)
    ent_res = place_marketable_entry_with_builder(
        TEST_AGENT_KEY,
        0,
        True,
        0.015,
        50_000.0,
        "0x" + "ab" * 16,
        builder_address=DEFAULT_BUILDER_ADDRESS,
        builder_fee_tenths_bps=100,
        testnet=True,
        transport_post=poster,
    )
    act = ent_res["payload"]["action"]
    assert act["builder"]["b"] == DEFAULT_BUILDER_ADDRESS.lower()
    assert act["builder"]["f"] == 100
    assert act["orders"][0]["r"] is False
    assert act["orders"][0]["t"] == {"limit": {"tif": "Ioc"}}

    # 3. Hard SL with reduceOnly: True
    sl_res = place_trigger_sl_order(
        TEST_AGENT_KEY,
        0,
        False,
        0.015,
        48_500.0,
        "0x" + "cd" * 16,
        testnet=True,
        transport_post=poster,
    )
    sl_wire = sl_res["payload"]["action"]["orders"][0]
    assert sl_wire["r"] is True
    assert sl_wire["t"]["trigger"]["isMarket"] is True
    assert sl_wire["t"]["trigger"]["tpsl"] == "sl"

    # 4. Modify/Replace SL cancels old oid and places new SL
    mod_res = modify_or_replace_sl(
        TEST_AGENT_KEY,
        0,
        7003,
        False,
        0.012,
        50_100.0,
        testnet=True,
        transport_post=poster,
    )
    assert mod_res["cancel"]["payload"]["action"]["type"] == "cancel"
    assert mod_res["new_sl_oid"] is not None

    # 5. Partial IOC close (TP1 / TP2 / Shock Cut)
    part_res = close_partial_ioc(
        TEST_AGENT_KEY,
        0,
        False,
        0.003,
        52_000.0,
        "0x" + "ef" * 16,
        builder_param={"b": DEFAULT_BUILDER_ADDRESS, "f": 100},
        testnet=True,
        transport_post=poster,
    )
    assert part_res["payload"]["action"]["orders"][0]["r"] is True
    assert part_res["payload"]["action"]["orders"][0]["t"] == {"limit": {"tif": "Ioc"}}


def test_mainnet_hard_lock_blocks_without_env_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MERIDIX_ENABLE_MAINNET_LIVE", raising=False)
    captured: list[tuple[str, dict[str, Any]]] = []
    poster = _make_mock_poster(captured)

    with pytest.raises(PermissionError, match="MAINNET_HARD_LOCKED"):
        place_marketable_entry_with_builder(
            TEST_AGENT_KEY,
            0,
            True,
            0.01,
            50_000.0,
            "0x" + "12" * 16,
            testnet=False,
            transport_post=poster,
        )
    assert len(captured) == 0

    # Authorized when MERIDIX_ENABLE_MAINNET_LIVE=1
    monkeypatch.setenv("MERIDIX_ENABLE_MAINNET_LIVE", "1")
    res = place_marketable_entry_with_builder(
        TEST_AGENT_KEY,
        0,
        True,
        0.01,
        50_000.0,
        "0x" + "12" * 16,
        testnet=False,
        transport_post=poster,
    )
    assert res["endpoint"] == "https://api.hyperliquid.xyz/exchange"
    assert len(captured) == 1


def test_11_asset_whitelist_and_live_broadcast_fanout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MERIDIX_VAULT_MASTER_KEY", TEST_VAULT_KEY)
    monkeypatch.delenv("MERIDIX_ENABLE_MAINNET_LIVE", raising=False)

    assert CORE_TRADING_ASSETS == frozenset({"BTC", "PAXG", "LINK", "DOGE"})
    assert len(ALLOWED_TRADING_ASSETS) == 11
    assert DYNAMIC_SUPER_TREND_ASSETS.issubset(ALLOWED_TRADING_ASSETS)

    for sym in ("BTC-PERP", "PAXG-PERP", "LINK-PERP", "DOGE-PERP", "SOL-PERP", "ETH-PERP"):
        ok, _, _ = enforce_asset_whitelist(sym)
        assert ok is True
    ok_bad, code_bad, _ = enforce_asset_whitelist("RUGPULLCOIN/USDT")
    assert ok_bad is False and code_bad == "BLOCKED_ASSET_WHITELIST"

    # End-to-end live_broadcast=True fanout on LINK-PERP (Testnet mocked transport)
    store = MeridixPlatformStore(db_path=tmp_path / "meridix_live_bc.sqlite3")
    user = store.create_user(email="live@meridix.trade", role="TRADER_FREE")
    uid = str(user["id"])
    store.connect_non_custodial_wallet(
        user_id=uid,
        user_main_address="0x" + "aa" * 20,
        builder_fee_approved=True,
    )
    store.grant_pro_subscription(user_id=uid, days=30, amount_usd=29.0, actor_role="SUPER_ADMIN")
    store.update_bot_config(
        user_id=uid,
        bot_enabled=True,
        risk_per_trade_pct=5.0,
        max_leverage=5,
        enabled_assets=["BTC-PERP", "PAXG-PERP", "LINK-PERP", "DOGE-PERP"],
    )

    captured: list[tuple[str, dict[str, Any]]] = []
    poster = _make_mock_poster(captured, oid_start=9001)
    results = dispatch_signal_fanout(
        store,
        asset="LINK-PERP",
        side="LONG",
        entry_price=15.0,
        stop_loss=14.4,
        signal_id="sig-link-live-1",
        conviction_tier="ULTRA_HIGH",
        equity_lookup=lambda _: 250.0,
        free_margin_lookup=lambda _: 250.0,
        live_broadcast=True,
        testnet=True,
        transport_post=poster,
    )
    assert len(results) == 1
    assert results[0].status == "EXECUTED"
    assert results[0].hl_symbol == "LINK"
    assert results[0].exchange_oid == "9002"
    assert results[0].sl_oid == "9003"
    # 3 L1 actions sent: updateLeverage -> IOC Entry w/ Builder -> Reduce-Only Hard SL
    assert len(captured) == 3
    assert captured[0][1]["action"]["type"] == "updateLeverage"
    assert captured[1][1]["action"]["builder"]["b"] == DEFAULT_BUILDER_ADDRESS.lower()
    assert captured[2][1]["action"]["orders"][0]["r"] is True

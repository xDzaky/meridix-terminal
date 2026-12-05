"""Sprint 4 Automated Tests: Nonce Anti-Replay, EIP-191 Signer Verification, JWT Gate & On-Chain Hyperliquid Verify."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import pytest
from eth_account import Account
from eth_account.messages import encode_defunct
from fastapi.testclient import TestClient

import src.api.main as api_main
from src.api.auth import clear_role_cache, create_hs256_jwt
from src.api.engine_service import SignalIntelligenceService
from src.api.main import create_app
from src.meridix.platform_store import MeridixPlatformStore

JWT_SECRET = "wallet-onboarding-test-jwt-secret-32-chars"
VAULT_KEY = "wallet-onboarding-test-vault-key-32-chars"


def _setup_app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[TestClient, MeridixPlatformStore, dict[str, str]]:
    db_file = tmp_path / "meridix_wallet.sqlite3"
    monkeypatch.setenv("MERIDIX_DB_PATH", str(db_file))
    monkeypatch.setenv("ENV", "staging")
    monkeypatch.setenv("MERIDIX_DEV_AUTH_BYPASS", "false")
    monkeypatch.setenv("SUPABASE_JWT_SECRET", JWT_SECRET)
    monkeypatch.setenv("MERIDIX_VAULT_MASTER_KEY", VAULT_KEY)
    monkeypatch.setenv("MERIDIX_ORIGIN_SECRET", "")
    monkeypatch.setenv("REDIS_URL", "")
    clear_role_cache()

    store = MeridixPlatformStore(str(db_file))
    user = store.create_user(email="trader@meridix.trade", role="TRADER_PRO")
    token = create_hs256_jwt(
        {"sub": user["id"], "email": "trader@meridix.trade", "exp": int(time.time()) + 3600},
        JWT_SECRET,
    )
    svc = SignalIntelligenceService(sqlite_override=":memory:", enable_live_rss=False)
    client = TestClient(create_app(service_override=svc))
    return client, store, {"Authorization": f"Bearer {token}"}


def test_wallet_nonce_single_use_anti_replay(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """First POST /wallet/connect with signed nonce succeeds (200); replaying same payload fails (400)."""
    client, _store, headers = _setup_app(tmp_path, monkeypatch)
    acct = Account.create()

    r_nonce = client.get(f"/api/v1/meridix/wallet/nonce?address={acct.address}", headers=headers)
    assert r_nonce.status_code == 200
    nonce_data = r_nonce.json()

    signed = Account.sign_message(encode_defunct(text=nonce_data["nonce_message"]), private_key=acct.key)
    payload = {
        "user_main_address": acct.address,
        "network": "HYPERLIQUID_TESTNET",
        "nonce_id": nonce_data["nonce_id"],
        "nonce_message": nonce_data["nonce_message"],
        "signature": signed.signature.hex(),
        "builder_fee_approved": True,  # Must be ignored by backend until on-chain verification!
    }

    r1 = client.post("/api/v1/meridix/wallet/connect", json=payload, headers=headers)
    assert r1.status_code == 200
    body = r1.json()
    assert body["agent_address"].startswith("0x")
    assert body["agent_verified"] is False
    assert body["builder_fee_approved"] is False

    # Replay attempt with exact same nonce + signature MUST be rejected with 400
    r2 = client.post("/api/v1/meridix/wallet/connect", json=payload, headers=headers)
    assert r2.status_code == 400


def test_wallet_connect_rejects_wrong_signer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Signing nonce for address A using address B's private key MUST be rejected with 400."""
    client, _store, headers = _setup_app(tmp_path, monkeypatch)
    acct_a = Account.create()
    acct_b = Account.create()

    r_nonce = client.get(f"/api/v1/meridix/wallet/nonce?address={acct_a.address}", headers=headers)
    assert r_nonce.status_code == 200
    nonce_data = r_nonce.json()

    wrong_sig = Account.sign_message(encode_defunct(text=nonce_data["nonce_message"]), private_key=acct_b.key)
    resp = client.post(
        "/api/v1/meridix/wallet/connect",
        json={
            "user_main_address": acct_a.address,
            "network": "HYPERLIQUID_TESTNET",
            "nonce_id": nonce_data["nonce_id"],
            "nonce_message": nonce_data["nonce_message"],
            "signature": wrong_sig.signature.hex(),
        },
        headers=headers,
    )
    assert resp.status_code == 400


def test_wallet_connect_requires_jwt(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Requests to /wallet/nonce, /wallet/connect, and /wallet/verify-onchain without JWT return 401."""
    client, _store, _headers = _setup_app(tmp_path, monkeypatch)
    acct = Account.create()

    assert client.get(f"/api/v1/meridix/wallet/nonce?address={acct.address}").status_code == 401
    assert client.post("/api/v1/meridix/wallet/connect", json={"user_main_address": acct.address}).status_code == 401
    assert client.post("/api/v1/meridix/wallet/verify-onchain", json={"network": "HYPERLIQUID_TESTNET"}).status_code == 401


def test_verify_onchain_rejects_unapproved_builder_fee(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """When Hyperliquid /info returns maxBuilderFee=0, backend MUST NOT activate builder_fee_approved."""
    client, _store, headers = _setup_app(tmp_path, monkeypatch)
    acct = Account.create()

    nonce_data = client.get(f"/api/v1/meridix/wallet/nonce?address={acct.address}", headers=headers).json()
    sig = Account.sign_message(encode_defunct(text=nonce_data["nonce_message"]), private_key=acct.key)
    conn = client.post(
        "/api/v1/meridix/wallet/connect",
        json={
            "user_main_address": acct.address,
            "network": "HYPERLIQUID_TESTNET",
            "nonce_id": nonce_data["nonce_id"],
            "nonce_message": nonce_data["nonce_message"],
            "signature": sig.signature.hex(),
        },
        headers=headers,
    ).json()

    async def _mock_hl_info(**_kwargs: Any) -> tuple[list[dict[str, Any]], int]:
        return ([{"address": conn["agent_address"], "validUntil": int(time.time() * 1000) + 86_400_000}], 0)

    monkeypatch.setattr(api_main, "_query_hyperliquid_onchain_status", _mock_hl_info)

    r_verify = client.post(
        "/api/v1/meridix/wallet/verify-onchain",
        json={"network": "HYPERLIQUID_TESTNET"},
        headers=headers,
    )
    assert r_verify.status_code == 200
    body = r_verify.json()
    assert body["agent_verified"] is True
    assert body["builder_fee_approved"] is False
    assert body["ready_to_trade"] is False


def test_verify_onchain_activates_when_agent_and_fee_valid(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """When Hyperliquid /info confirms extraAgents + maxBuilderFee=100, backend unlocks READY_TO_TRADE."""
    client, _store, headers = _setup_app(tmp_path, monkeypatch)
    acct = Account.create()

    nonce_data = client.get(f"/api/v1/meridix/wallet/nonce?address={acct.address}", headers=headers).json()
    sig = Account.sign_message(encode_defunct(text=nonce_data["nonce_message"]), private_key=acct.key)
    conn = client.post(
        "/api/v1/meridix/wallet/connect",
        json={
            "user_main_address": acct.address,
            "network": "HYPERLIQUID_TESTNET",
            "nonce_id": nonce_data["nonce_id"],
            "nonce_message": nonce_data["nonce_message"],
            "signature": sig.signature.hex(),
        },
        headers=headers,
    ).json()

    async def _mock_hl_info(**_kwargs: Any) -> tuple[list[dict[str, Any]], int]:
        return ([{"address": conn["agent_address"], "validUntil": int(time.time() * 1000) + 86_400_000}], 100)

    monkeypatch.setattr(api_main, "_query_hyperliquid_onchain_status", _mock_hl_info)

    r_verify = client.post(
        "/api/v1/meridix/wallet/verify-onchain",
        json={"network": "HYPERLIQUID_TESTNET"},
        headers=headers,
    )
    assert r_verify.status_code == 200
    body = r_verify.json()
    assert body["agent_verified"] is True
    assert body["builder_fee_approved"] is True
    assert body["approved_max_fee_bps"] == 100
    assert body["ready_to_trade"] is True
    assert body["detail"] == "CONNECTED & VERIFIED ON-CHAIN"

"""FIX-05 Hybrid Billing Webhook Signature Verification & Idempotency Tests."""

from __future__ import annotations

import hashlib
import hmac
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from src.api.main import app
from src.meridix.platform_store import MeridixPlatformStore


def test_stripe_webhook_rejects_bad_sig_and_is_idempotent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "webhooks.sqlite3"
    secret = "whsec_meridix_test_secret"
    monkeypatch.setenv("MERIDIX_DB_PATH", str(db_path))
    monkeypatch.setenv("STRIPE_WEBHOOK_SECRET", secret)

    store = MeridixPlatformStore(db_path=db_path)
    user = store.create_user(email="sub@meridix.io", role="TRADER_FREE")

    payload = {
        "id": "evt_test_001",
        "type": "payment_succeeded",
        "data": {"object": {"user_id": user["id"], "amount_usd": 29.0}},
    }
    raw = json.dumps(payload).encode("utf-8")
    valid_sig = hmac.new(secret.encode("utf-8"), raw, hashlib.sha256).hexdigest()

    client = TestClient(app)

    # 1. Invalid signature -> 401
    r_bad = client.post(
        "/api/v1/webhooks/stripe",
        content=raw,
        headers={"Stripe-Signature": "t=123,v1=deadbeef", "Content-Type": "application/json"},
    )
    assert r_bad.status_code == 401

    # 2. Valid signature (1st delivery) -> activates TRADER_PRO & logs 1 revenue_ledger row
    r_ok1 = client.post(
        "/api/v1/webhooks/stripe",
        content=raw,
        headers={"Stripe-Signature": f"t=123,v1={valid_sig}", "Content-Type": "application/json"},
    )
    assert r_ok1.status_code == 200
    assert r_ok1.json()["status"] == "activated"

    # 3. Duplicate delivery of same event_id -> ignored (revenue stays $29.00, NOT $58.00!)
    r_ok2 = client.post(
        "/api/v1/webhooks/stripe",
        content=raw,
        headers={"Stripe-Signature": f"t=123,v1={valid_sig}", "Content-Type": "application/json"},
    )
    assert r_ok2.status_code == 200
    assert r_ok2.json()["status"] == "duplicate_ignored"

    rev = store.get_revenue_summary()
    assert rev["subscription_usd"] == 29.0
    assert len(rev["entries"]) == 1

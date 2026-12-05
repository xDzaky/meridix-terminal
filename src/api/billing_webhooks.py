"""MERIDIX Hybrid Billing Webhooks (Stripe, Midtrans, Crypto USDC) — FIX-05.

Implements HMAC / SHA-512 signature verification and strict event_id idempotency:
- Duplicate webhook events are acknowledged safely without double-crediting revenue_ledger.
- `payment_succeeded` / `subscription_active` activates TRADER_PRO & records SUBSCRIPTION revenue.
- `subscription_canceled` / `past_due` marks subscription EXPIRED (open positions remain protected by reconciler).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
from typing import Any

from fastapi import APIRouter, Header, HTTPException, Request

from src.meridix.platform_store import MeridixPlatformStore

router = APIRouter(prefix="/api/v1/webhooks", tags=["billing-webhooks"])


def _verify_hmac_sha256(raw_body: bytes, signature: str | None, secret_env: str) -> None:
    secret = (os.getenv(secret_env) or "").strip()
    if not secret:
        raise HTTPException(status_code=401, detail=f"Webhook secret {secret_env} not configured.")
    if not signature:
        raise HTTPException(status_code=401, detail="Missing webhook signature header.")
    # Support both raw hex and Stripe-style `t=...,v1=<hex>` header formats
    sig_val = signature.strip()
    if "v1=" in sig_val:
        for part in sig_val.split(","):
            if part.strip().startswith("v1="):
                sig_val = part.strip()[3:]
                break
    expected = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig_val.lower(), expected.lower()):
        raise HTTPException(status_code=401, detail="Invalid webhook HMAC signature.")


def _process_billing_event(
    *,
    provider: str,
    event_id: str,
    event_type: str,
    user_id: str,
    amount_usd: float,
    days: int = 30,
) -> dict[str, Any]:
    store = MeridixPlatformStore()
    if not store.claim_webhook_event(event_id=event_id, provider=provider):
        return {"status": "duplicate_ignored", "event_id": event_id}

    ev = event_type.lower()
    if ev in ("payment_succeeded", "subscription_active", "invoice.paid", "settlement"):
        sub = store.grant_pro_subscription(
            user_id=user_id,
            days=days,
            amount_usd=amount_usd,
            provider=provider,  # type: ignore[arg-type]
            actor_role="SUPER_ADMIN",
            status="ACTIVE",
            invoice_ref=event_id,
        )
        return {"status": "activated", "event_id": event_id, "subscription": sub}

    if ev in ("subscription_canceled", "past_due", "customer.subscription.deleted", "expire", "cancel"):
        store.expire_user_subscription(user_id=user_id)
        return {"status": "expired", "event_id": event_id, "user_id": user_id}

    return {"status": "ignored_event_type", "event_id": event_id, "event_type": event_type}


@router.post("/stripe")
async def stripe_webhook(
    request: Request,
    stripe_signature: str | None = Header(default=None, alias="Stripe-Signature"),
) -> dict[str, Any]:
    raw = await request.body()
    _verify_hmac_sha256(raw, stripe_signature, "STRIPE_WEBHOOK_SECRET")
    try:
        payload = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Invalid JSON payload.") from exc

    event_id = str(payload.get("id") or "").strip()
    event_type = str(payload.get("type") or "").strip()
    data_obj = payload.get("data", {}).get("object", {}) if isinstance(payload.get("data"), dict) else {}
    user_id = str(data_obj.get("user_id") or payload.get("user_id") or "").strip()
    amount_usd = float(data_obj.get("amount_usd") or payload.get("amount_usd") or 29.0)
    if not event_id or not user_id:
        raise HTTPException(status_code=400, detail="Missing id or user_id in Stripe webhook.")

    return _process_billing_event(
        provider="STRIPE",
        event_id=event_id,
        event_type=event_type,
        user_id=user_id,
        amount_usd=amount_usd,
    )


@router.post("/midtrans")
async def midtrans_webhook(request: Request) -> dict[str, Any]:
    raw = await request.body()
    try:
        payload = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Invalid JSON payload.") from exc

    server_key = (os.getenv("MIDTRANS_SERVER_KEY") or "").strip()
    if not server_key:
        raise HTTPException(status_code=401, detail="MIDTRANS_SERVER_KEY not configured.")

    order_id = str(payload.get("order_id") or "")
    status_code = str(payload.get("status_code") or "")
    gross_amount = str(payload.get("gross_amount") or "")
    sig_key = str(payload.get("signature_key") or "")
    expected = hashlib.sha512(f"{order_id}{status_code}{gross_amount}{server_key}".encode()).hexdigest()
    if not sig_key or not hmac.compare_digest(sig_key.lower(), expected.lower()):
        raise HTTPException(status_code=401, detail="Invalid Midtrans SHA-512 signature_key.")

    user_id = str(payload.get("user_id") or "").strip()
    tx_status = str(payload.get("transaction_status") or "settlement")
    amount_usd = float(payload.get("amount_usd") or 19.0)
    if not order_id or not user_id:
        raise HTTPException(status_code=400, detail="Missing order_id or user_id.")

    return _process_billing_event(
        provider="MIDTRANS",
        event_id=f"midtrans:{order_id}:{tx_status}",
        event_type=tx_status,
        user_id=user_id,
        amount_usd=amount_usd,
    )


@router.post("/crypto")
async def crypto_usdc_webhook(
    request: Request,
    x_meridix_signature: str | None = Header(default=None, alias="X-Meridix-Signature"),
) -> dict[str, Any]:
    raw = await request.body()
    _verify_hmac_sha256(raw, x_meridix_signature, "CRYPTO_WEBHOOK_SECRET")
    try:
        payload = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Invalid JSON payload.") from exc

    event_id = str(payload.get("tx_hash") or payload.get("id") or "").strip()
    user_id = str(payload.get("user_id") or "").strip()
    event_type = str(payload.get("event") or "payment_succeeded")
    amount_usd = float(payload.get("amount_usd") or 29.0)
    if not event_id or not user_id:
        raise HTTPException(status_code=400, detail="Missing tx_hash/id or user_id.")

    return _process_billing_event(
        provider="CRYPTO_USDC",
        event_id=f"usdc:{event_id}",
        event_type=event_type,
        user_id=user_id,
        amount_usd=amount_usd,
    )

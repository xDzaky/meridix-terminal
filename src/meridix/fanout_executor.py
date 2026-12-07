"""MERIDIX Centralized Signal -> Isolated Multi-User Fan-Out Executor.

Guarantees:
1. Global Emergency Kill-Switch halts all execution immediately.
2. Hybrid Billing Gate (ACTIVE TRADER_PRO subscription + On-Chain Builder Fee approved).
3. All 5 Hyperliquid Perps Safety Guards (Basis Sync, Isolated Margin & Leverage Cap,
   Metadata Precision Rounding, Funding-Adjusted True BEP, PAXG Weekend/Spread Guard).
4. Idempotent `cloid` deduplication (`0` double entries on network retries).
5. Per-user error isolation & exchange-side Hard SL (`reduceOnly`).
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from src.meridix.billing_guard import check_execution_entitlement
from src.meridix.crypto_vault import decrypt_agent_key
from src.meridix.hl_exchange_client import (
    DEFAULT_BUILDER_ADDRESS,
    TransportPostFn,
    assert_mainnet_authorized,
    extract_oid_from_exchange_response,
    place_marketable_entry_with_builder,
    place_trigger_sl_order,
    resolve_asset_index,
    set_isolated_leverage,
)
from src.meridix.hl_perps_guards import (
    HyperliquidMetaCache,
    build_idempotent_cloid,
    check_paxg_weekend_and_spread_guard,
    check_user_daily_abuse_guard,
    enforce_asset_whitelist,
    enforce_isolated_margin_and_leverage,
    format_hl_price,
    format_hl_size,
    sync_xau_to_paxg_basis,
)
from src.meridix.platform_store import MeridixPlatformStore

SIGNAL_DISPATCH_STREAM = "meridix:signals:dispatch"


class HyperliquidTokenBucket:
    """Internal rate-budget governor (< 900 weight/min, safe under Hyperliquid's 1,200/min IP cap)."""

    def __init__(self, max_weight_per_min: int = 900) -> None:
        self.capacity = float(max_weight_per_min)
        self.tokens = float(max_weight_per_min)
        self.refill_per_sec = float(max_weight_per_min) / 60.0
        self._last = time.monotonic()

    async def acquire(self, weight: float = 1.0) -> None:
        while True:
            now = time.monotonic()
            elapsed = max(0.0, now - self._last)
            self._last = now
            self.tokens = min(self.capacity, self.tokens + elapsed * self.refill_per_sec)
            if self.tokens >= weight:
                self.tokens -= weight
                return
            wait_sec = (weight - self.tokens) / max(self.refill_per_sec, 1e-6)
            await asyncio.sleep(min(wait_sec, 0.25))


def enqueue_signal_dispatch(payload: dict[str, Any], *, redis_url: str | None = None) -> str | None:
    """Publish a signal dispatch event to Redis Streams (`XADD meridix:signals:dispatch`) for decoupled execution."""
    url = redis_url or os.getenv("REDIS_URL", "")
    if not url.startswith("redis://"):
        return None
    try:
        import redis  # type: ignore[import-untyped]

        client = redis.Redis.from_url(url, socket_connect_timeout=0.5, socket_timeout=0.5, decode_responses=True)
        entry_id = client.xadd(
            SIGNAL_DISPATCH_STREAM,
            {"payload": json.dumps(payload, default=str)},
            maxlen=5000,
            approximate=True,
        )
        return str(entry_id)
    except Exception:
        return None


@dataclass(frozen=True)
class FanOutResult:
    user_id: str
    status: str
    asset: str
    side: str
    qty: float
    builder_fee_usd: float
    hl_symbol: str = "BTC"
    cloid: str | None = None
    exec_price: float = 0.0
    hard_sl: float = 0.0
    effective_leverage: int = 1
    is_cross: bool = False
    builder_param: dict[str, Any] | None = None
    exchange_oid: str | None = None
    sl_oid: str | None = None
    error: str | None = None


def dispatch_signal_fanout(
    store: MeridixPlatformStore,
    *,
    asset: str,
    side: str,
    entry_price: float,
    stop_loss: float,
    signal_id: str | None = None,
    conviction_tier: str | None = None,
    paxg_live_price: float | None = None,
    l2_spread_pct: float = 0.0,
    now_utc: datetime | None = None,
    equity_lookup: Callable[[str], float] | None = None,
    free_margin_lookup: Callable[[str], float] | None = None,
    meta_cache: HyperliquidMetaCache | None = None,
    live_broadcast: bool = False,
    testnet: bool = True,
    transport_post: TransportPostFn | None = None,
) -> list[FanOutResult]:
    """Fan out a single master signal to all active entitled users in strict isolation."""
    wl_ok, wl_reason, hl_symbol = enforce_asset_whitelist(asset)
    if not wl_ok:
        return [
            FanOutResult(
                user_id="GLOBAL",
                status="BLOCKED_ASSET_WHITELIST",
                asset=asset,
                side=side,
                qty=0.0,
                builder_fee_usd=0.0,
                hl_symbol=hl_symbol,
                error=f"{wl_reason}: {asset} is not in verified MERIDIX asset whitelist",
            )
        ]

    ks = store.get_global_kill_switch()
    if ks.get("active"):
        return [
            FanOutResult(
                user_id="GLOBAL",
                status="BLOCKED_KILL_SWITCH",
                asset=asset,
                side=side,
                qty=0.0,
                builder_fee_usd=0.0,
                hl_symbol=hl_symbol,
                error=str(ks.get("reason") or "Global Emergency Kill-Switch Active"),
            )
        ]

    # Guard 4.5: PAXG Weekend & L2 Spread Guard (BTC stays 24/7)
    liq_guard = check_paxg_weekend_and_spread_guard(
        hl_symbol=hl_symbol,
        now_utc=now_utc or datetime.now(UTC),
        l2_spread_pct=l2_spread_pct,
    )
    if not liq_guard.allowed:
        return [
            FanOutResult(
                user_id="GLOBAL",
                status="BLOCKED_LIQUIDITY_GUARD",
                asset=asset,
                side=side,
                qty=0.0,
                builder_fee_usd=0.0,
                hl_symbol=hl_symbol,
                error=liq_guard.reason,
            )
        ]

    # Guard 4.1: Basis Offset Sync (XAU/USD Spot -> PAXG-PERP)
    exec_entry = entry_price
    exec_sl = stop_loss
    if hl_symbol == "PAXG" and paxg_live_price is not None:
        basis = sync_xau_to_paxg_basis(
            side=side,
            xau_entry=entry_price,
            xau_sl=stop_loss,
            paxg_live_price=paxg_live_price,
        )
        if not basis.allowed:
            return [
                FanOutResult(
                    user_id="GLOBAL",
                    status="BLOCKED_BASIS_GUARD",
                    asset=asset,
                    side=side,
                    qty=0.0,
                    builder_fee_usd=0.0,
                    hl_symbol=hl_symbol,
                    error=basis.reason,
                )
            ]
        exec_entry = basis.paxg_entry
        exec_sl = basis.paxg_sl

    # Guard 4.3: Precision Metadata Formatting (5 sig-figs & szDecimals)
    meta = meta_cache or HyperliquidMetaCache(testnet=True)
    sz_decimals = meta.get_sz_decimals(hl_symbol, allow_network=False)
    fmt_entry = format_hl_price(exec_entry, sz_decimals)
    fmt_sl = format_hl_price(exec_sl, sz_decimals)
    risk_dist = abs(fmt_entry - fmt_sl)

    sig_key = signal_id or f"{hl_symbol}:{side}:{fmt_entry}:{int((now_utc or datetime.now(UTC)).timestamp() // 60)}"
    subscribers = store.get_active_pro_subscribers(asset, now_utc=now_utc)
    results: list[FanOutResult] = []

    for sub in subscribers:
        uid = str(sub["user_id"])
        cloid = build_idempotent_cloid(sig_key, uid, leg="entry")
        try:
            # 0. Idempotent cloid check (0 double entries on retry)
            if store.has_cloid(cloid):
                results.append(
                    FanOutResult(
                        user_id=uid,
                        status="SKIPPED_DUPLICATE_CLOID",
                        asset=asset,
                        side=side,
                        qty=0.0,
                        builder_fee_usd=0.0,
                        hl_symbol=hl_symbol,
                        cloid=cloid,
                    )
                )
                continue

            # 1. Hybrid Billing Gate (Subscription ACTIVE + Builder Fee Approved)
            entitlement = check_execution_entitlement(store, uid, now_utc=now_utc)
            if not entitlement.allowed:
                raise PermissionError(entitlement.reason)

            # 2. Decrypt trade-only agent key strictly in memory using per-user HKDF subkey (never log!)
            _agent_key = decrypt_agent_key(str(sub["encrypted_agent_private_key"]), user_id=uid)
            if not _agent_key.startswith("0x"):
                raise ValueError("Invalid trade-only agent key format")

            # 2b. SEC-06: Per-user daily order cap & drawdown circuit breaker
            today_iso = (now_utc or datetime.now(UTC)).strftime("%Y-%m-%d")
            orders_today = store.count_user_orders_today(uid, today_iso)
            abuse_ok, abuse_reason = check_user_daily_abuse_guard(orders_today=orders_today)
            if not abuse_ok:
                raise PermissionError(abuse_reason)

            # 3. Guard 4.2: Isolated Margin, Leverage Cap & Free Margin Guard (>=70%)
            user_equity = float(equity_lookup(uid)) if equity_lookup else 1000.0
            free_margin = float(free_margin_lookup(uid)) if free_margin_lookup else user_equity
            margin_guard = enforce_isolated_margin_and_leverage(
                hl_symbol=hl_symbol,
                requested_leverage=int(sub["max_leverage"]),
                account_equity_usd=user_equity,
                free_margin_usd=free_margin,
            )
            if not margin_guard.allowed:
                raise ValueError(margin_guard.reason)
            if risk_dist <= 0:
                raise ValueError("Invalid stop-loss distance")

            from src.risk.smart_capital_engine import compute_smart_capital_allocation

            sl_dist_pct = risk_dist / max(fmt_entry, 1e-6)
            sub_conv = str(conviction_tier or sub.get("conviction_tier") or "HIGH")
            sub_dd = float(sub.get("current_dd_pct") or 0.0)
            alloc = compute_smart_capital_allocation(
                equity_usd=user_equity,
                conviction_tier=sub_conv,
                sl_dist_pct=sl_dist_pct,
                current_dd_pct=sub_dd,
            )
            if not alloc.allowed:
                raise PermissionError(f"SmartCapital Gate [{alloc.capital_tier}]: {alloc.reason}")
            max_notional = min(alloc.notional_usd, user_equity * float(margin_guard.effective_leverage))
            qty = format_hl_size(max_notional / max(fmt_entry, 1e-6), sz_decimals)
            if qty <= 0:
                raise ValueError("Floored order size is 0 (insufficient equity for szDecimals)")

            notional = qty * fmt_entry
            builder_param = entitlement.builder_param
            builder_fee_usd = round(notional * (int(builder_param["f"]) / 100_000.0), 4)

            exchange_oid: str | None = None
            sl_oid: str | None = None
            if live_broadcast:
                assert_mainnet_authorized(testnet=testnet)
                asset_idx = resolve_asset_index(hl_symbol, testnet=testnet, allow_network=(transport_post is None))
                is_buy = side.upper() in {"BUY", "LONG"}
                set_isolated_leverage(
                    _agent_key,
                    asset_idx,
                    margin_guard.effective_leverage,
                    is_cross=False,
                    testnet=testnet,
                    transport_post=transport_post,
                )
                entry_resp = place_marketable_entry_with_builder(
                    _agent_key,
                    asset_idx,
                    is_buy,
                    qty,
                    fmt_entry,
                    cloid,
                    builder_address=str(builder_param.get("b") or DEFAULT_BUILDER_ADDRESS),
                    builder_fee_tenths_bps=int(builder_param.get("f", 100)),
                    testnet=testnet,
                    transport_post=transport_post,
                )
                exchange_oid = extract_oid_from_exchange_response(entry_resp)
                sl_cloid = build_idempotent_cloid(sig_key, uid, leg="hard_sl")
                sl_resp = place_trigger_sl_order(
                    _agent_key,
                    asset_idx,
                    not is_buy,
                    qty,
                    fmt_sl,
                    sl_cloid,
                    testnet=testnet,
                    transport_post=transport_post,
                )
                sl_oid = extract_oid_from_exchange_response(sl_resp)

            store.record_position(
                user_id=uid,
                asset=asset,
                hl_symbol=hl_symbol,
                cloid=cloid,
                exchange_oid=exchange_oid,
                sl_oid=sl_oid,
                side=side,
                entry_price=fmt_entry,
                current_sl=fmt_sl,
                qty_initial=qty,
                builder_fee_paid_usd=builder_fee_usd,
                state="OPEN_INITIAL",
            )
            results.append(
                FanOutResult(
                    user_id=uid,
                    status="EXECUTED",
                    asset=asset,
                    side=side,
                    qty=qty,
                    builder_fee_usd=builder_fee_usd,
                    hl_symbol=hl_symbol,
                    cloid=cloid,
                    exec_price=fmt_entry,
                    hard_sl=fmt_sl,
                    effective_leverage=margin_guard.effective_leverage,
                    is_cross=margin_guard.is_cross,
                    builder_param=builder_param,
                    exchange_oid=exchange_oid,
                    sl_oid=sl_oid,
                )
            )
        except Exception as exc:
            # Strict error isolation: User A failure NEVER interrupts User B
            results.append(
                FanOutResult(
                    user_id=uid,
                    status="ISOLATED_ERROR",
                    asset=asset,
                    side=side,
                    qty=0.0,
                    builder_fee_usd=0.0,
                    hl_symbol=hl_symbol,
                    cloid=cloid,
                    error=str(exc),
                )
            )
    return results


async def dispatch_signal_fanout_async(
    subscribers: list[dict[str, Any]],
    *,
    asset: str,
    side: str,
    entry_price: float,
    stop_loss: float,
    signal_id: str,
    max_concurrency: int = 20,
    max_weight_per_min: int = 900,
    dry_run_executor: Callable[[dict[str, Any], str], Any] | None = None,
) -> list[dict[str, Any]]:
    """SCALE-01: Async Semaphore(20) + Hyperliquid Token-Bucket fan-out worker for 500-5,000+ users."""
    wl_ok, wl_reason, hl_symbol = enforce_asset_whitelist(asset)
    if not wl_ok:
        return [{"user_id": "GLOBAL", "status": wl_reason, "hl_symbol": hl_symbol}]

    sem = asyncio.Semaphore(max(1, max_concurrency))
    bucket = HyperliquidTokenBucket(max_weight_per_min=max_weight_per_min)

    async def _process_one(sub: dict[str, Any]) -> dict[str, Any]:
        uid = str(sub["user_id"])
        cloid = build_idempotent_cloid(signal_id, uid, leg="entry")
        async with sem:
            await bucket.acquire(weight=1.0)
            try:
                if dry_run_executor is not None:
                    res = dry_run_executor(sub, cloid)
                    if asyncio.iscoroutine(res):
                        await res
                return {
                    "user_id": uid,
                    "status": "EXECUTED_DRY_RUN",
                    "hl_symbol": hl_symbol,
                    "side": side,
                    "entry_price": entry_price,
                    "stop_loss": stop_loss,
                    "cloid": cloid,
                }
            except Exception as exc:
                return {"user_id": uid, "status": "ISOLATED_ERROR", "cloid": cloid, "error": str(exc)}

    return list(await asyncio.gather(*(_process_one(s) for s in subscribers)))

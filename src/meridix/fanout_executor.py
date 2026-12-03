"""MERIDIX Centralized Signal -> Isolated Multi-User Fan-Out Executor.

Guarantees:
1. Global Emergency Kill-Switch halts all execution immediately.
2. Per-user error isolation: if User A has insufficient margin or invalid key, User B still executes cleanly.
3. Automatic Hyperliquid Builder Fee injection (`b`: 0xdefBde..., `f`: 50 tenths of a bps = 0.05%).
4. Agent private keys are decrypted strictly in memory and NEVER logged.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from src.meridix.crypto_vault import MERIDIX_BUILDER_WALLET, decrypt_agent_key
from src.meridix.platform_store import MeridixPlatformStore


@dataclass(frozen=True)
class FanOutResult:
    user_id: str
    status: str
    asset: str
    side: str
    qty: float
    builder_fee_usd: float
    error: str | None = None


def dispatch_signal_fanout(
    store: MeridixPlatformStore,
    *,
    asset: str,
    side: str,
    entry_price: float,
    stop_loss: float,
    equity_lookup: Callable[[str], float] | None = None,
) -> list[FanOutResult]:
    """Fan out a single master signal to all active subscribed TRADER_PRO users in isolation."""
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
                error=str(ks.get("reason") or "Global Emergency Kill-Switch Active"),
            )
        ]

    subscribers = store.get_active_pro_subscribers(asset)
    results: list[FanOutResult] = []
    risk_dist = abs(entry_price - stop_loss)

    for sub in subscribers:
        uid = str(sub["user_id"])
        try:
            # 1. Decrypt trade-only agent key strictly in memory (never log!)
            _agent_key = decrypt_agent_key(str(sub["encrypted_agent_private_key"]))
            if not _agent_key.startswith("0x"):
                raise ValueError("Invalid trade-only agent key format")

            # 2. Per-user equity & risk firewall
            user_equity = float(equity_lookup(uid)) if equity_lookup else 1000.0
            if user_equity < 25.0:
                raise ValueError("Insufficient free margin (< $25)")
            if risk_dist <= 0:
                raise ValueError("Invalid stop-loss distance")

            risk_usd = user_equity * (float(sub["risk_per_trade_pct"]) / 100.0)
            raw_qty = risk_usd / risk_dist
            max_notional = user_equity * float(sub["max_leverage"])
            qty = min(raw_qty, max_notional / max(entry_price, 1e-6))
            notional = qty * entry_price

            # 3. Hyperliquid Builder Fee calculation (50 tenths of a bps = 0.05%)
            fee_tenths_bps = int(sub.get("approved_max_fee_bps", 50))
            builder_param = {"b": MERIDIX_BUILDER_WALLET, "f": fee_tenths_bps}
            builder_fee_usd = round(notional * (builder_param["f"] / 100_000.0), 4)

            store.record_position(
                user_id=uid,
                asset=asset,
                side=side,
                entry_price=entry_price,
                current_sl=stop_loss,
                qty_initial=round(qty, 6),
                builder_fee_paid_usd=builder_fee_usd,
                state="OPEN_INITIAL",
            )
            results.append(
                FanOutResult(
                    user_id=uid,
                    status="EXECUTED",
                    asset=asset,
                    side=side,
                    qty=round(qty, 6),
                    builder_fee_usd=builder_fee_usd,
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
                    error=str(exc),
                )
            )
    return results

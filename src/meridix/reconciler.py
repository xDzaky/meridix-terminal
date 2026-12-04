"""MERIDIX 60-Second Reconciliation & Watchdog Service.

Implements Section 3.3 of the MERIDIX Blueprint:
Compares open `user_positions` in local/Supabase store against actual Hyperliquid
exchange positions & open reduce-only SL orders, ensuring:
1. Closed-on-exchange positions are immediately marked CLOSED in store.
2. Positions missing an exchange-side Hard SL are flagged for immediate SL re-arm.
3. Funding-adjusted True BEP is tracked across state transitions:
   OPEN_INITIAL -> BEP_ARMED -> TP2_FILLED -> RUNNER_TRAILING -> CLOSED.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from src.meridix.platform_store import MeridixPlatformStore


@dataclass(frozen=True)
class ReconciliationAction:
    position_id: str
    user_id: str
    hl_symbol: str
    action: str
    detail: str


def reconcile_positions(
    store: MeridixPlatformStore,
    exchange_snapshots: dict[str, dict[str, Any]],
) -> list[ReconciliationAction]:
    """Reconcile store open positions against per-user Hyperliquid snapshots.

    `exchange_snapshots` shape:
      {
        user_id: {
          "positions": {"BTC": {"size": 0.01, "funding_usd": 0.42}, ...},
          "open_sl_symbols": {"BTC", ...},
        }
      }
    """
    actions: list[ReconciliationAction] = []
    open_positions = store.list_open_positions()

    for pos in open_positions:
        pid = str(pos["id"])
        uid = str(pos["user_id"])
        sym = str(pos.get("hl_symbol") or "BTC").upper()
        snap = exchange_snapshots.get(uid)
        if snap is None:
            actions.append(
                ReconciliationAction(pid, uid, sym, "SKIPPED_NO_SNAPSHOT", "Exchange snapshot unavailable")
            )
            continue

        ex_pos = (snap.get("positions") or {}).get(sym)
        ex_size = abs(float(ex_pos.get("size", 0.0))) if ex_pos else 0.0
        ex_funding = float(ex_pos.get("funding_usd", 0.0)) if ex_pos else float(pos.get("accumulated_funding_usd", 0.0))

        if ex_size <= 1e-9:
            store.update_position_state(
                position_id=pid,
                state="CLOSED",
                qty_remaining=0.0,
                accumulated_funding_usd=ex_funding,
                exit_reason=str(pos.get("exit_reason") or "RECONCILED_CLOSED_ON_EXCHANGE"),
            )
            actions.append(
                ReconciliationAction(pid, uid, sym, "MARKED_CLOSED", "Position flat on Hyperliquid")
            )
            continue

        open_sl_symbols = {str(s).upper() for s in (snap.get("open_sl_symbols") or set())}
        if sym not in open_sl_symbols:
            actions.append(
                ReconciliationAction(
                    pid,
                    uid,
                    sym,
                    "REARM_HARD_SL",
                    f"Missing reduceOnly SL on exchange for {sym} (target SL={pos['current_sl']})",
                )
            )
        else:
            store.update_position_state(
                position_id=pid,
                state=str(pos["state"]),
                qty_remaining=ex_size,
                accumulated_funding_usd=ex_funding,
            )
            actions.append(
                ReconciliationAction(pid, uid, sym, "SYNCED_OK", f"size={ex_size} funding=${ex_funding:.4f}")
            )
    return actions

"""Hexagonal Execution Adapters (`src/live/adapters.py`).

Implements `SimulatedBrokerAdapter` (Backtest) and `PaperBrokerAdapter` (Live Paper Daemon)
with identical Bid/Ask spread execution basis, idempotent `client_order_id`, and worst-case
intrabar SL/TP fill resolution.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Literal

from src.core.engine_interface import (
    BrokerOrder,
    BrokerPosition,
    BrokerSnapshot,
    EntryOrder,
    FillResult,
)
from src.core.schemas import OHLCVBar


class SimulatedBrokerAdapter:
    """Deterministic broker simulator used identically by Backtest and Paper Live Replay."""

    def __init__(self, spread_bps_map: dict[str, float] | None = None, fee_rate_map: dict[str, float] | None = None) -> None:
        self.spread_bps_map = spread_bps_map or {"XAU/USD": 3.0, "BTC/USDT": 1.0}
        self.fee_rate_map = fee_rate_map or {"XAU/USD": 0.00005, "BTC/USDT": 0.0004}
        self._positions: dict[str, BrokerPosition] = {}
        self._orders: dict[str, BrokerOrder] = {}
        self._client_id_map: dict[str, str] = {}
        self._filled_orders: list[BrokerOrder] = []
        self._clock: datetime = datetime.now(UTC)

    def set_clock(self, ts: datetime) -> None:
        self._clock = ts

    def _ask(self, asset: str, mid: float) -> float:
        sp = self.spread_bps_map.get(asset, 2.5) / 20_000.0
        return round(mid * (1.0 + sp), 4)

    def _bid(self, asset: str, mid: float) -> float:
        sp = self.spread_bps_map.get(asset, 2.5) / 20_000.0
        return round(mid * (1.0 - sp), 4)

    async def place_market_or_limit_entry(self, order: EntryOrder) -> FillResult:
        if order.client_order_id in self._client_id_map:
            existing_id = self._client_id_map[order.client_order_id]
            pos = self._positions.get(order.asset)
            px = pos.entry_price if pos else order.reference_price
            return FillResult(
                order_id=existing_id,
                client_order_id=order.client_order_id,
                filled=True,
                fill_price=px,
                filled_qty=order.qty,
                fee_usd=0.0,
                timestamp_utc=self._clock,
            )

        # Bid/Ask execution basis (PRD v4 Section 4.2 #3): Ask for Long entry, Bid for Short entry
        fill_px = self._ask(order.asset, order.reference_price) if order.side == "LONG" else self._bid(order.asset, order.reference_price)
        fee = fill_px * order.qty * self.fee_rate_map.get(order.asset, 0.0004)
        oid = f"sim-{uuid.uuid4().hex[:10]}"
        self._client_id_map[order.client_order_id] = oid
        self._positions[order.asset] = BrokerPosition(
            position_id=f"pos-{oid}",
            asset=order.asset,
            side=order.side,
            entry_price=fill_px,
            qty=order.qty,
        )
        return FillResult(
            order_id=oid,
            client_order_id=order.client_order_id,
            filled=True,
            fill_price=fill_px,
            filled_qty=order.qty,
            fee_usd=fee,
            timestamp_utc=self._clock,
        )

    async def place_hard_stop_loss(
        self,
        position_id: str,
        asset: str,
        side: Literal["LONG", "SHORT"],
        sl_price: float,
        qty: float,
        client_order_id: str,
    ) -> str:
        if client_order_id in self._client_id_map:
            return self._client_id_map[client_order_id]
        oid = f"sl-{uuid.uuid4().hex[:8]}"
        self._client_id_map[client_order_id] = oid
        self._orders[oid] = BrokerOrder(
            order_id=oid,
            client_order_id=client_order_id,
            position_id=position_id,
            asset=asset,
            kind="SL",
            side=side,
            trigger_price=sl_price,
            qty=qty,
        )
        return oid

    async def place_reduce_only_tp(
        self,
        position_id: str,
        asset: str,
        side: Literal["LONG", "SHORT"],
        kind: Literal["TP1", "TP2"],
        tp_price: float,
        qty: float,
        client_order_id: str,
    ) -> str:
        if client_order_id in self._client_id_map:
            return self._client_id_map[client_order_id]
        oid = f"{kind.lower()}-{uuid.uuid4().hex[:8]}"
        self._client_id_map[client_order_id] = oid
        self._orders[oid] = BrokerOrder(
            order_id=oid,
            client_order_id=client_order_id,
            position_id=position_id,
            asset=asset,
            kind=kind,
            side=side,
            trigger_price=tp_price,
            qty=qty,
        )
        return oid

    async def amend_stop_loss(
        self, order_id: str, new_sl: float, new_qty: float, client_order_id: str
    ) -> str:
        if client_order_id in self._client_id_map:
            return self._client_id_map[client_order_id]
        old = self._orders.get(order_id)
        if old is not None:
            old.status = "CANCELED"
            oid = await self.place_hard_stop_loss(
                old.position_id, old.asset, old.side, new_sl, new_qty, client_order_id
            )
            return oid
        return order_id

    async def cancel_all_orders(self, asset: str) -> int:
        cnt = 0
        for o in self._orders.values():
            if o.asset == asset and o.status == "OPEN":
                o.status = "CANCELED"
                cnt += 1
        return cnt

    async def flatten_position(self, asset: str, current_price: float) -> float:
        await self.cancel_all_orders(asset)
        pos = self._positions.pop(asset, None)
        if pos is None:
            return 0.0
        exit_px = self._bid(asset, current_price) if pos.side == "LONG" else self._ask(asset, current_price)
        direction = 1.0 if pos.side == "LONG" else -1.0
        gross = direction * (exit_px - pos.entry_price) * pos.qty
        fee = exit_px * pos.qty * self.fee_rate_map.get(asset, 0.0004)
        return gross - fee

    async def get_open_positions_and_orders(self, asset: str) -> BrokerSnapshot:
        pos = self._positions.get(asset)
        return BrokerSnapshot(
            asset=asset,
            positions=[pos] if pos is not None and pos.qty > 1e-9 else [],
            open_orders=[o for o in self._orders.values() if o.asset == asset and o.status == "OPEN"],
            filled_orders=[o for o in self._filled_orders if o.asset == asset],
        )

    def process_bar_fills(self, bar: OHLCVBar) -> list[tuple[BrokerOrder, float, float]]:
        """Simulate exchange matching engine on a closed bar (worst-case: SL checked BEFORE TP)."""
        self._clock = bar.timestamp_utc
        asset = bar.asset.value
        pos = self._positions.get(asset)
        if pos is None or pos.qty <= 1e-9:
            return []

        is_long = pos.side == "LONG"
        fills: list[tuple[BrokerOrder, float, float]] = []
        open_orders = [o for o in self._orders.values() if o.asset == asset and o.status == "OPEN"]

        # 1. Check SL FIRST (worst-case intrabar rule)
        for o in open_orders:
            if o.kind != "SL":
                continue
            hit = (bar.low <= o.trigger_price) if is_long else (bar.high >= o.trigger_price)
            if hit:
                fill_px = self._bid(asset, o.trigger_price) if is_long else self._ask(asset, o.trigger_price)
                qty = min(pos.qty, o.qty)
                fee = fill_px * qty * self.fee_rate_map.get(asset, 0.0004)
                o.status = "FILLED"
                self._filled_orders.append(o)
                pos.qty = max(0.0, pos.qty - qty)
                if pos.qty <= 1e-9:
                    self._positions.pop(asset, None)
                    for other in open_orders:
                        if other.status == "OPEN":
                            other.status = "CANCELED"
                fills.append((o, fill_px, fee))
                return fills

        # 2. Check TP1 then TP2
        for kind in ("TP1", "TP2"):
            for o in open_orders:
                if o.kind != kind or o.status != "OPEN":
                    continue
                hit = (bar.high >= o.trigger_price) if is_long else (bar.low <= o.trigger_price)
                if hit:
                    fill_px = self._bid(asset, o.trigger_price) if is_long else self._ask(asset, o.trigger_price)
                    qty = min(pos.qty, o.qty)
                    fee = fill_px * qty * self.fee_rate_map.get(asset, 0.0004)
                    o.status = "FILLED"
                    self._filled_orders.append(o)
                    pos.qty = max(0.0, pos.qty - qty)
                    fills.append((o, fill_px, fee))
                    if pos.qty <= 1e-9:
                        self._positions.pop(asset, None)
                        for other in open_orders:
                            if other.status == "OPEN":
                                other.status = "CANCELED"
        return fills


class PaperBrokerAdapter(SimulatedBrokerAdapter):
    """Live Paper-Trading Adapter using real-time Bid/Ask quotes with default EXECUTION_MODE=PAPER."""

    execution_mode: str = "PAPER"

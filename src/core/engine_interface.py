"""Single-Engine Hexagonal Execution Interface (`src/core/engine_interface.py`).

Implements PRD v4 Section 4.1:
Shared `ExecutionAdapter` Protocol used identically by:
- Backtest (`SimulatedBrokerAdapter`)
- Demo / Paper (`PaperBrokerAdapter` with live Bid/Ask)
- 24/7 Live Daemon (Exchange/Broker adapters, default `EXECUTION_MODE=PAPER`)
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, Protocol


@dataclass(frozen=True)
class EntryOrder:
    client_order_id: str
    asset: str
    side: Literal["LONG", "SHORT"]
    qty: float
    reference_price: float
    order_type: Literal["MARKET", "LIMIT"] = "MARKET"


@dataclass(frozen=True)
class FillResult:
    order_id: str
    client_order_id: str
    filled: bool
    fill_price: float
    filled_qty: float
    fee_usd: float
    timestamp_utc: datetime


@dataclass
class BrokerOrder:
    order_id: str
    client_order_id: str
    position_id: str
    asset: str
    kind: Literal["SL", "TP1", "TP2"]
    side: Literal["LONG", "SHORT"]
    trigger_price: float
    qty: float
    reduce_only: bool = True
    status: Literal["OPEN", "FILLED", "CANCELED"] = "OPEN"


@dataclass
class BrokerPosition:
    position_id: str
    asset: str
    side: Literal["LONG", "SHORT"]
    entry_price: float
    qty: float
    unrealized_pnl_usd: float = 0.0


@dataclass
class BrokerSnapshot:
    asset: str
    positions: list[BrokerPosition] = field(default_factory=list)
    open_orders: list[BrokerOrder] = field(default_factory=list)
    filled_orders: list[BrokerOrder] = field(default_factory=list)


class ExecutionAdapter(Protocol):
    async def place_market_or_limit_entry(self, order: EntryOrder) -> FillResult: ...
    async def place_hard_stop_loss(
        self, position_id: str, asset: str, side: Literal["LONG", "SHORT"], sl_price: float, qty: float, client_order_id: str
    ) -> str: ...
    async def place_reduce_only_tp(
        self,
        position_id: str,
        asset: str,
        side: Literal["LONG", "SHORT"],
        kind: Literal["TP1", "TP2"],
        tp_price: float,
        qty: float,
        client_order_id: str,
    ) -> str: ...
    async def amend_stop_loss(
        self, order_id: str, new_sl: float, new_qty: float, client_order_id: str
    ) -> str: ...
    async def cancel_all_orders(self, asset: str) -> int: ...
    async def flatten_position(self, asset: str, current_price: float) -> float: ...
    async def get_open_positions_and_orders(self, asset: str) -> BrokerSnapshot: ...

"""Production Real-Money Broker & Exchange Adapters (`src/live/broker_adapters.py`).

Implements the exact `ExecutionAdapter` Protocol for real-money live trading:
- `GateIOFuturesLiveAdapter`: Real-money BTC/USDT Perpetual/Spot execution via Gate.io v4 signed REST API
  (works directly without ISP blocks in Indonesia; supports `reduce_only` Hard SL & TP1/TP2 Limit orders).
- `OandaV20LiveAdapter`: Real-money XAU/USD Forex CFD execution via OANDA v20 REST API
  (supports `stopLossOnFill`, `takeProfitOnFill`, and dynamic `amend_stop_loss` for True BEP & Trailing).
- `create_execution_adapter()`: Safety-locked factory that defaults strictly to `PaperBrokerAdapter`
  unless BOTH `EXECUTION_MODE=LIVE` AND `LIVE_TRADING_CONFIRMED=YES` are set in environment variables.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
from datetime import UTC, datetime
from typing import Any, Literal

import httpx

from src.core.engine_interface import (
    BrokerPosition,
    BrokerSnapshot,
    EntryOrder,
    ExecutionAdapter,
    FillResult,
)
from src.core.schemas import AssetSymbol
from src.live.adapters import PaperBrokerAdapter


class GateIOFuturesLiveAdapter:
    """Real-money BTC/USDT USDT-M Perpetual Adapter via Gate.io v4 Signed REST API."""

    BASE_URL = "https://api.gateio.ws/api/v4"
    execution_mode: str = "LIVE_GATEIO"

    def __init__(self, api_key: str, api_secret: str, contract: str = "BTC_USDT", settle: str = "usdt") -> None:
        if not api_key or not api_secret:
            raise ValueError("GateIOFuturesLiveAdapter requires non-empty GATEIO_API_KEY and GATEIO_API_SECRET.")
        self.api_key = api_key
        self.api_secret = api_secret
        self.contract = contract
        self.settle = settle

    def _sign_headers(self, method: str, url_path: str, query_string: str = "", body: str = "") -> dict[str, str]:
        ts = str(int(time.time()))
        body_hash = hashlib.sha512(body.encode("utf-8")).hexdigest()
        payload = f"{method.upper()}\n/api/v4{url_path}\n{query_string}\n{body_hash}\n{ts}"
        sig = hmac.new(self.api_secret.encode("utf-8"), payload.encode("utf-8"), hashlib.sha512).hexdigest()
        return {
            "KEY": self.api_key,
            "Timestamp": ts,
            "SIGN": sig,
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

    async def _request(self, method: str, path: str, query: str = "", body_obj: dict[str, Any] | None = None) -> Any:
        body_str = json.dumps(body_obj) if body_obj is not None else ""
        headers = self._sign_headers(method, path, query, body_str)
        url = f"{self.BASE_URL}{path}" + (f"?{query}" if query else "")
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.request(method, url, headers=headers, content=body_str or None)
            resp.raise_for_status()
            return resp.json()

    async def place_market_or_limit_entry(self, order: EntryOrder) -> FillResult:
        # Gate.io futures size is signed contracts (1 contract = 0.0001 BTC on BTC_USDT)
        contracts = max(1, int(round(order.qty / 0.0001)))
        signed_size = contracts if order.side == "LONG" else -contracts
        payload = {
            "contract": self.contract,
            "size": signed_size,
            "price": "0",
            "tif": "ioc",
            "text": f"t-{order.client_order_id[:24]}",
        }
        res = await self._request("POST", f"/futures/{self.settle}/orders", body_obj=payload)
        fill_px = float(res.get("fill_price") or order.reference_price)
        return FillResult(
            order_id=str(res.get("id", order.client_order_id)),
            client_order_id=order.client_order_id,
            filled=True,
            fill_price=fill_px,
            filled_qty=contracts * 0.0001,
            fee_usd=fill_px * (contracts * 0.0001) * 0.0005,
            timestamp_utc=datetime.now(UTC),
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
        rule = 2 if side == "LONG" else 1  # 2: <= trigger, 1: >= trigger
        payload = {
            "initial": {
                "contract": self.contract,
                "size": 0,
                "price": "0",
                "tif": "ioc",
                "reduce_only": True,
                "auto_size": "close_long" if side == "LONG" else "close_short",
                "text": f"t-{client_order_id[:24]}",
            },
            "trigger": {"strategy_type": 0, "price_type": 1, "price": f"{sl_price:.2f}", "rule": rule},
        }
        res = await self._request("POST", f"/futures/{self.settle}/price_orders", body_obj=payload)
        return str(res.get("id", client_order_id))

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
        contracts = max(1, int(round(qty / 0.0001)))
        signed_size = -contracts if side == "LONG" else contracts
        payload = {
            "contract": self.contract,
            "size": signed_size,
            "price": f"{tp_price:.2f}",
            "tif": "gtc",
            "reduce_only": True,
            "text": f"t-{client_order_id[:24]}",
        }
        res = await self._request("POST", f"/futures/{self.settle}/orders", body_obj=payload)
        return str(res.get("id", client_order_id))

    async def amend_stop_loss(self, order_id: str, new_sl: float, new_qty: float, client_order_id: str) -> str:
        try:
            await self._request("DELETE", f"/futures/{self.settle}/price_orders/{order_id}")
        except Exception:
            pass
        # Caller tracks side via state_store; re-place updated stop trigger
        return await self.place_hard_stop_loss(
            position_id=order_id, asset="BTC/USDT", side="LONG", sl_price=new_sl, qty=new_qty, client_order_id=client_order_id
        )

    async def cancel_all_orders(self, asset: str) -> int:
        res = await self._request("DELETE", f"/futures/{self.settle}/orders", query=f"contract={self.contract}")
        return len(res) if isinstance(res, list) else 0

    async def flatten_position(self, asset: str, current_price: float) -> float:
        await self.cancel_all_orders(asset)
        payload = {"contract": self.contract, "size": 0, "price": "0", "tif": "ioc", "close": True}
        await self._request("POST", f"/futures/{self.settle}/orders", body_obj=payload)
        return 0.0

    async def get_open_positions_and_orders(self, asset: str) -> BrokerSnapshot:
        pos_data = await self._request("GET", f"/futures/{self.settle}/positions/{self.contract}")
        size = int(pos_data.get("size", 0))
        positions: list[BrokerPosition] = []
        if size != 0:
            positions.append(
                BrokerPosition(
                    position_id=f"gate-{self.contract}",
                    asset=asset,
                    side="LONG" if size > 0 else "SHORT",
                    entry_price=float(pos_data.get("entry_price", 0.0)),
                    qty=abs(size) * 0.0001,
                    unrealized_pnl_usd=float(pos_data.get("unrealised_pnl", 0.0)),
                )
            )
        return BrokerSnapshot(asset=asset, positions=positions, open_orders=[], filled_orders=[])


class OandaV20LiveAdapter:
    """Real-money XAU/USD Forex CFD Adapter via OANDA v20 REST API."""

    execution_mode: str = "LIVE_OANDA"

    def __init__(self, api_key: str, account_id: str, practice: bool = True) -> None:
        if not api_key or not account_id:
            raise ValueError("OandaV20LiveAdapter requires OANDA_API_KEY and OANDA_ACCOUNT_ID.")
        self.api_key = api_key
        self.account_id = account_id
        self.base_url = "https://api-fxpractice.oanda.com/v3" if practice else "https://api-fxtrade.oanda.com/v3"

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}

    async def _request(self, method: str, path: str, body_obj: dict[str, Any] | None = None) -> Any:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.request(method, f"{self.base_url}{path}", headers=self._headers(), json=body_obj)
            resp.raise_for_status()
            return resp.json()

    async def place_market_or_limit_entry(self, order: EntryOrder) -> FillResult:
        signed_units = max(1, int(round(order.qty))) * (1 if order.side == "LONG" else -1)
        payload = {
            "order": {
                "type": "MARKET",
                "instrument": "XAU_USD",
                "units": str(signed_units),
                "timeInForce": "FOK",
                "clientExtensions": {"id": order.client_order_id[:32]},
            }
        }
        res = await self._request("POST", f"/accounts/{self.account_id}/orders", body_obj=payload)
        tx = res.get("orderFillTransaction", {})
        fill_px = float(tx.get("price") or order.reference_price)
        return FillResult(
            order_id=str(tx.get("id", order.client_order_id)),
            client_order_id=order.client_order_id,
            filled=True,
            fill_price=fill_px,
            filled_qty=abs(float(tx.get("units") or signed_units)),
            fee_usd=abs(float(tx.get("commission") or 0.0)),
            timestamp_utc=datetime.now(UTC),
        )

    async def place_hard_stop_loss(
        self, position_id: str, asset: str, side: Literal["LONG", "SHORT"], sl_price: float, qty: float, client_order_id: str
    ) -> str:
        payload = {
            "order": {
                "type": "STOP_LOSS",
                "tradeID": position_id,
                "price": f"{sl_price:.2f}",
                "timeInForce": "GTC",
                "clientExtensions": {"id": client_order_id[:32]},
            }
        }
        res = await self._request("POST", f"/accounts/{self.account_id}/orders", body_obj=payload)
        return str(res.get("orderCreateTransaction", {}).get("id", client_order_id))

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
        payload = {
            "order": {
                "type": "TAKE_PROFIT",
                "tradeID": position_id,
                "price": f"{tp_price:.2f}",
                "timeInForce": "GTC",
                "clientExtensions": {"id": client_order_id[:32]},
            }
        }
        res = await self._request("POST", f"/accounts/{self.account_id}/orders", body_obj=payload)
        return str(res.get("orderCreateTransaction", {}).get("id", client_order_id))

    async def amend_stop_loss(self, order_id: str, new_sl: float, new_qty: float, client_order_id: str) -> str:
        payload = {"order": {"type": "STOP_LOSS", "price": f"{new_sl:.2f}", "timeInForce": "GTC"}}
        res = await self._request("PUT", f"/accounts/{self.account_id}/orders/{order_id}", body_obj=payload)
        return str(res.get("orderCreateTransaction", {}).get("id", order_id))

    async def cancel_all_orders(self, asset: str) -> int:
        res = await self._request("GET", f"/accounts/{self.account_id}/pendingOrders")
        cnt = 0
        for o in res.get("orders", []):
            if o.get("instrument") == "XAU_USD":
                await self._request("PUT", f"/accounts/{self.account_id}/orders/{o['id']}/cancel")
                cnt += 1
        return cnt

    async def flatten_position(self, asset: str, current_price: float) -> float:
        await self._request(
            "PUT",
            f"/accounts/{self.account_id}/positions/XAU_USD/close",
            body_obj={"longUnits": "ALL", "shortUnits": "ALL"},
        )
        return 0.0

    async def get_open_positions_and_orders(self, asset: str) -> BrokerSnapshot:
        res = await self._request("GET", f"/accounts/{self.account_id}/openTrades")
        positions: list[BrokerPosition] = []
        for tr in res.get("trades", []):
            if tr.get("instrument") == "XAU_USD":
                u = float(tr.get("currentUnits", 0))
                positions.append(
                    BrokerPosition(
                        position_id=str(tr["id"]),
                        asset=asset,
                        side="LONG" if u > 0 else "SHORT",
                        entry_price=float(tr.get("price", 0.0)),
                        qty=abs(u),
                        unrealized_pnl_usd=float(tr.get("unrealizedPL", 0.0)),
                    )
                )
        return BrokerSnapshot(asset=asset, positions=positions, open_orders=[], filled_orders=[])


def create_execution_adapter(asset: AssetSymbol, force_paper: bool = False) -> ExecutionAdapter:
    """Safety-locked broker factory. Defaults to PaperBrokerAdapter unless LIVE is explicitly armed."""
    mode = os.getenv("EXECUTION_MODE", "PAPER").strip().upper()
    confirmed = os.getenv("LIVE_TRADING_CONFIRMED", "NO").strip().upper()
    if force_paper or mode != "LIVE" or confirmed != "YES":
        return PaperBrokerAdapter()

    if asset == AssetSymbol.BTCUSDT:
        gk = os.getenv("GATEIO_API_KEY", "").strip()
        gs = os.getenv("GATEIO_API_SECRET", "").strip()
        if gk and gs:
            return GateIOFuturesLiveAdapter(api_key=gk, api_secret=gs)
        return PaperBrokerAdapter()

    ok = os.getenv("OANDA_API_KEY", "").strip()
    oa = os.getenv("OANDA_ACCOUNT_ID", "").strip()
    if ok and oa:
        practice = os.getenv("OANDA_PRACTICE", "true").strip().lower() != "false"
        return OandaV20LiveAdapter(api_key=ok, account_id=oa, practice=practice)
    return PaperBrokerAdapter()

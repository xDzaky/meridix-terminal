"""Official Hyperliquid L1 Exchange Order Broadcaster (`src/meridix/hl_exchange_client.py`).

Implements zero-dependency Hyperliquid L1 Phantom-Agent EIP-712 signing using `eth_account` +
canonical MessagePack encoding, supporting both Hyperliquid Testnet and Mainnet:
- `set_isolated_leverage(...)` — enforces Isolated Margin (`isCross=False`) before entry
- `place_marketable_entry_with_builder(...)` — IOC entry with 15–25 bps slippage cap, idempotent `cloid`, & Builder Fee
- `place_trigger_sl_order(...)` — exchange-native `reduceOnly: True` Hard Stop-Loss (`tpsl: "sl"`)
- `modify_or_replace_sl(...)` — cancel + replace exchange SL for BEP / TP2 Floor / Uncapped Chandelier Runner
- `close_partial_ioc(...)` — `reduceOnly: True` IOC partial exit for TP1 18%, TP2 30%, Flash-Shock & Moss Cuts

SECURITY:
- Mainnet broadcasting (`testnet=False`) is HARD-LOCKED OFF unless `MERIDIX_ENABLE_MAINNET_LIVE=1` is set in `.env`.
- Trade-only agent private keys are used strictly in memory and NEVER logged or persisted in responses.
"""

from __future__ import annotations

import os
import struct
import time
from collections.abc import Callable
from decimal import Decimal
from typing import Any

import httpx
from eth_account import Account
from eth_utils import keccak

HYPERLIQUID_EXCHANGE_MAINNET = "https://api.hyperliquid.xyz/exchange"
HYPERLIQUID_EXCHANGE_TESTNET = "https://api.hyperliquid-testnet.xyz/exchange"
HYPERLIQUID_INFO_MAINNET = "https://api.hyperliquid.xyz/info"
HYPERLIQUID_INFO_TESTNET = "https://api.hyperliquid-testnet.xyz/info"

DEFAULT_BUILDER_ADDRESS = "0xdefBde7C8Fbf4b48f940566Cb5fC262347Fa089F"

# Fallback asset indices (verified against Hyperliquid universe; live `/info` meta always overrides)
_FALLBACK_ASSET_INDEX: dict[str, int] = {
    "BTC": 0,
    "ETH": 1,
    "SOL": 5,
    "AVAX": 6,
    "BNB": 7,
    "DOGE": 12,
    "XRP": 25,
    "LINK": 18,
    "SUI": 14,
    "PAXG": 122,
    "HYPE": 159,
}
_META_INDEX_CACHE: dict[bool, tuple[float, dict[str, int]]] = {}

TransportPostFn = Callable[[str, dict[str, Any]], dict[str, Any]]


def assert_mainnet_authorized(*, testnet: bool) -> None:
    """Hard server-policy gate preventing accidental Mainnet order broadcast."""
    if not testnet and os.getenv("MERIDIX_ENABLE_MAINNET_LIVE", "").strip() != "1":
        raise PermissionError(
            "MAINNET_HARD_LOCKED: Set MERIDIX_ENABLE_MAINNET_LIVE=1 in .env to authorize Hyperliquid Mainnet broadcast."
        )


def _fmt_wire_decimal(val: float) -> str:
    """Format float to Hyperliquid L1 canonical wire string (no scientific notation, no trailing zeros)."""
    d = Decimal(f"{float(val):.8f}").normalize()
    s = format(d, "f")
    return "0" if s in {"-0", ""} else s


def _pack_msgpack(obj: Any) -> bytes:
    """Minimal RFC-compliant MessagePack encoder for Hyperliquid L1 action payloads (zero external deps)."""
    if obj is None:
        return b"\xc0"
    if isinstance(obj, bool):
        return b"\xc3" if obj else b"\xc2"
    if isinstance(obj, int):
        if 0 <= obj <= 0x7F:
            return bytes([obj])
        if -32 <= obj < 0:
            return struct.pack("b", obj)
        if 0 <= obj <= 0xFF:
            return b"\xcc" + struct.pack(">B", obj)
        if 0 <= obj <= 0xFFFF:
            return b"\xcd" + struct.pack(">H", obj)
        if 0 <= obj <= 0xFFFFFFFF:
            return b"\xce" + struct.pack(">I", obj)
        if 0 <= obj <= 0xFFFFFFFFFFFFFFFF:
            return b"\xcf" + struct.pack(">Q", obj)
        return b"\xd3" + struct.pack(">q", obj)
    if isinstance(obj, float):
        return b"\xcb" + struct.pack(">d", obj)
    if isinstance(obj, str):
        b = obj.encode("utf-8")
        n = len(b)
        if n <= 31:
            return bytes([0xA0 | n]) + b
        if n <= 0xFF:
            return b"\xd9" + struct.pack(">B", n) + b
        if n <= 0xFFFF:
            return b"\xda" + struct.pack(">H", n) + b
        return b"\xdb" + struct.pack(">I", n) + b
    if isinstance(obj, (list, tuple)):
        n = len(obj)
        head = (
            bytes([0x90 | n])
            if n <= 15
            else (b"\xdc" + struct.pack(">H", n) if n <= 0xFFFF else b"\xdd" + struct.pack(">I", n))
        )
        return head + b"".join(_pack_msgpack(x) for x in obj)
    if isinstance(obj, dict):
        n = len(obj)
        head = (
            bytes([0x80 | n])
            if n <= 15
            else (b"\xde" + struct.pack(">H", n) if n <= 0xFFFF else b"\xdf" + struct.pack(">I", n))
        )
        return head + b"".join(_pack_msgpack(k) + _pack_msgpack(v) for k, v in obj.items())
    raise TypeError(f"Unsupported msgpack type: {type(obj).__name__}")


def sign_hyperliquid_l1_action(
    *,
    agent_key: str,
    action: dict[str, Any],
    nonce: int,
    testnet: bool = True,
    vault_address: str | None = None,
) -> dict[str, Any]:
    """Sign a Hyperliquid L1 exchange action via official Phantom-Agent EIP-712 typed data."""
    packed = _pack_msgpack(action) + nonce.to_bytes(8, "big")
    if vault_address:
        packed += b"\x01" + bytes.fromhex(vault_address.lower().removeprefix("0x"))
    else:
        packed += b"\x00"
    connection_id = keccak(packed)

    domain = {
        "name": "Exchange",
        "version": "1",
        "chainId": 1337,
        "verifyingContract": "0x0000000000000000000000000000000000000000",
    }
    types = {
        "Agent": [
            {"name": "source", "type": "string"},
            {"name": "connectionId", "type": "bytes32"},
        ]
    }
    message = {
        "source": "b" if testnet else "a",
        "connectionId": connection_id,
    }
    acct = Account.from_key(agent_key)
    signed = acct.sign_typed_data(domain_data=domain, message_types=types, message_data=message)
    return {
        "r": hex(signed.r),
        "s": hex(signed.s),
        "v": int(signed.v),
    }


def _default_post(url: str, payload: dict[str, Any]) -> dict[str, Any]:
    with httpx.Client(timeout=12.0) as client:
        resp = client.post(url, json=payload)
        resp.raise_for_status()
        data = resp.json()
        return data if isinstance(data, dict) else {"status": "ok", "response": data}


def _broadcast_action(
    *,
    agent_key: str,
    action: dict[str, Any],
    testnet: bool = True,
    nonce: int | None = None,
    transport_post: TransportPostFn | None = None,
) -> dict[str, Any]:
    assert_mainnet_authorized(testnet=testnet)
    use_nonce = int(nonce if nonce is not None else time.time() * 1000)
    sig = sign_hyperliquid_l1_action(agent_key=agent_key, action=action, nonce=use_nonce, testnet=testnet)
    envelope = {
        "action": action,
        "nonce": use_nonce,
        "signature": sig,
        "vaultAddress": None,
    }
    url = HYPERLIQUID_EXCHANGE_TESTNET if testnet else HYPERLIQUID_EXCHANGE_MAINNET
    poster = transport_post or _default_post
    resp = poster(url, envelope)
    return {"endpoint": url, "nonce": use_nonce, "payload": envelope, "response": resp}


def resolve_asset_index(
    hl_symbol: str,
    *,
    testnet: bool = True,
    allow_network: bool = True,
) -> int:
    """Resolve Hyperliquid integer asset index for a perpetual symbol via cached `/info` meta."""
    sym = hl_symbol.upper().strip()
    now_m = time.monotonic()
    cached = _META_INDEX_CACHE.get(testnet)
    if cached and (now_m - cached[0]) <= 600.0 and sym in cached[1]:
        return cached[1][sym]

    if allow_network:
        try:
            url = HYPERLIQUID_INFO_TESTNET if testnet else HYPERLIQUID_INFO_MAINNET
            with httpx.Client(timeout=8.0) as client:
                resp = client.post(url, json={"type": "meta"})
                resp.raise_for_status()
                universe = (resp.json() or {}).get("universe") or []
                mapping = {str(item.get("name", "")).upper(): idx for idx, item in enumerate(universe)}
                if mapping:
                    _META_INDEX_CACHE[testnet] = (now_m, mapping)
                    if sym in mapping:
                        return mapping[sym]
        except Exception:
            pass

    if sym in _FALLBACK_ASSET_INDEX:
        return _FALLBACK_ASSET_INDEX[sym]
    raise KeyError(f"Unknown Hyperliquid asset index for symbol: {sym}")


def extract_oid_from_exchange_response(resp_envelope: dict[str, Any]) -> str | None:
    """Extract Hyperliquid order ID (`oid`) from a filled or resting exchange response."""
    resp = resp_envelope.get("response") if isinstance(resp_envelope, dict) else None
    if not isinstance(resp, dict):
        return None
    inner = resp.get("response") if isinstance(resp.get("response"), dict) else resp
    data = inner.get("data") if isinstance(inner, dict) else None
    statuses = data.get("statuses") if isinstance(data, dict) else None
    if isinstance(statuses, list) and statuses:
        st0 = statuses[0]
        if isinstance(st0, dict):
            if isinstance(st0.get("filled"), dict) and st0["filled"].get("oid") is not None:
                return str(st0["filled"]["oid"])
            if isinstance(st0.get("resting"), dict) and st0["resting"].get("oid") is not None:
                return str(st0["resting"]["oid"])
            if st0.get("error"):
                raise RuntimeError(f"Hyperliquid order rejected: {st0['error']}")
    return None


def set_isolated_leverage(
    agent_key: str,
    asset_index: int,
    leverage: int,
    *,
    is_cross: bool = False,
    testnet: bool = True,
    transport_post: TransportPostFn | None = None,
) -> dict[str, Any]:
    """Enforce Isolated Margin (`isCross=False`) & leverage cap on Hyperliquid before entry."""
    action = {
        "type": "updateLeverage",
        "asset": int(asset_index),
        "isCross": bool(is_cross),
        "leverage": max(1, int(leverage)),
    }
    return _broadcast_action(agent_key=agent_key, action=action, testnet=testnet, transport_post=transport_post)


def place_marketable_entry_with_builder(
    agent_key: str,
    asset_index: int,
    is_buy: bool,
    size: float,
    limit_px: float,
    cloid: str,
    *,
    builder_address: str = DEFAULT_BUILDER_ADDRESS,
    builder_fee_tenths_bps: int = 100,
    slippage_bps: float = 20.0,
    testnet: bool = True,
    transport_post: TransportPostFn | None = None,
) -> dict[str, Any]:
    """Send IOC marketable entry order with 15–25 bps slippage cap, idempotent `cloid`, & Builder Fee."""
    slip_mult = 1.0 + (slippage_bps / 10_000.0) if is_buy else 1.0 - (slippage_bps / 10_000.0)
    capped_px = limit_px * slip_mult
    order_wire: dict[str, Any] = {
        "a": int(asset_index),
        "b": bool(is_buy),
        "p": _fmt_wire_decimal(capped_px),
        "s": _fmt_wire_decimal(size),
        "r": False,
        "t": {"limit": {"tif": "Ioc"}},
        "c": cloid,
    }
    action: dict[str, Any] = {
        "type": "order",
        "orders": [order_wire],
        "grouping": "na",
        "builder": {
            "b": builder_address.lower(),
            "f": int(builder_fee_tenths_bps),
        },
    }
    return _broadcast_action(agent_key=agent_key, action=action, testnet=testnet, transport_post=transport_post)


def place_trigger_sl_order(
    agent_key: str,
    asset_index: int,
    is_buy_close: bool,
    size: float,
    trigger_px: float,
    cloid: str,
    *,
    testnet: bool = True,
    transport_post: TransportPostFn | None = None,
) -> dict[str, Any]:
    """Place exchange-native Hard Stop-Loss (`reduceOnly: True`, `tpsl: 'sl'`) immediately after entry."""
    px_str = _fmt_wire_decimal(trigger_px)
    order_wire: dict[str, Any] = {
        "a": int(asset_index),
        "b": bool(is_buy_close),
        "p": px_str,
        "s": _fmt_wire_decimal(size),
        "r": True,
        "t": {
            "trigger": {
                "isMarket": True,
                "triggerPx": px_str,
                "tpsl": "sl",
            }
        },
        "c": cloid,
    }
    action: dict[str, Any] = {
        "type": "order",
        "orders": [order_wire],
        "grouping": "na",
    }
    return _broadcast_action(agent_key=agent_key, action=action, testnet=testnet, transport_post=transport_post)


def modify_or_replace_sl(
    agent_key: str,
    asset_index: int,
    old_oid: int | str | None,
    is_buy_close: bool,
    remaining_size: float,
    new_sl_px: float,
    *,
    cloid: str | None = None,
    testnet: bool = True,
    transport_post: TransportPostFn | None = None,
) -> dict[str, Any]:
    """Cancel prior exchange SL (if any) and place updated reduce-only trigger SL (BEP / TP2 Floor / Chandelier)."""
    cancel_res: dict[str, Any] | None = None
    if old_oid is not None and str(old_oid).isdigit():
        cancel_action = {
            "type": "cancel",
            "cancels": [{"a": int(asset_index), "o": int(old_oid)}],
        }
        cancel_res = _broadcast_action(
            agent_key=agent_key,
            action=cancel_action,
            testnet=testnet,
            transport_post=transport_post,
        )
    new_cloid = cloid or f"0x{keccak(f'sl:{asset_index}:{new_sl_px}:{time.time_ns()}'.encode()).hex()[:32]}"
    sl_res = place_trigger_sl_order(
        agent_key=agent_key,
        asset_index=asset_index,
        is_buy_close=is_buy_close,
        size=remaining_size,
        trigger_px=new_sl_px,
        cloid=new_cloid,
        testnet=testnet,
        transport_post=transport_post,
    )
    return {"cancel": cancel_res, "new_sl": sl_res, "new_sl_oid": extract_oid_from_exchange_response(sl_res)}


def close_partial_ioc(
    agent_key: str,
    asset_index: int,
    is_buy_close: bool,
    partial_size: float,
    limit_px: float,
    cloid: str,
    *,
    builder_param: dict[str, Any] | None = None,
    slippage_bps: float = 25.0,
    testnet: bool = True,
    transport_post: TransportPostFn | None = None,
) -> dict[str, Any]:
    """Close partial position via `reduceOnly: True` IOC order (TP1 18%, TP2 30%, Flash-Shock, Moss Cut)."""
    slip_mult = 1.0 + (slippage_bps / 10_000.0) if is_buy_close else 1.0 - (slippage_bps / 10_000.0)
    capped_px = limit_px * slip_mult
    order_wire: dict[str, Any] = {
        "a": int(asset_index),
        "b": bool(is_buy_close),
        "p": _fmt_wire_decimal(capped_px),
        "s": _fmt_wire_decimal(partial_size),
        "r": True,
        "t": {"limit": {"tif": "Ioc"}},
        "c": cloid,
    }
    action: dict[str, Any] = {
        "type": "order",
        "orders": [order_wire],
        "grouping": "na",
    }
    if builder_param and builder_param.get("b") and builder_param.get("f") is not None:
        action["builder"] = {
            "b": str(builder_param["b"]).lower(),
            "f": int(builder_param["f"]),
        }
    return _broadcast_action(agent_key=agent_key, action=action, testnet=testnet, transport_post=transport_post)

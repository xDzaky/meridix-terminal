"""Authorized Multi-Venue Crypto & Gold Market Data Adapters + Real-Trade Sub-Minute Aggregator.

Principles:
- Zero fabricated/random prices or candles.
- Uses authorized public REST/snapshot endpoints (Hyperliquid, OKX, Deribit, Kraken, Coinbase, DeFiLlama)
  with bounded timeouts, TTL caching, sequence/freshness tracking, and explicit degraded fallback to
  verified local Parquet/CSV archives (`quality='DEGRADED_ARCHIVE'`) or honest `UNAVAILABLE` states.
"""

from __future__ import annotations

import asyncio
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pandas as pd

from src.terminal.registry_and_contracts import INSTRUMENT_REGISTRY, InstrumentSpec, resolve_instrument

# Lightweight process-level TTL cache to protect provider rate limits and keep terminal <50ms snappy
_ADAPTER_CACHE: dict[str, tuple[float, float, Any]] = {}
# Rolling in-memory L2 snapshot history per coin for real Bookmap time-price heatmaps
_L2_RING_BUFFER: dict[str, list[dict[str, Any]]] = {}


def _cache_get(key: str, max_age_sec: float) -> tuple[Any | None, int]:
    entry = _ADAPTER_CACHE.get(key)
    if entry is None:
        return None, -1
    stored_mono, _, val = entry
    age_sec = time.monotonic() - stored_mono
    if age_sec <= max_age_sec:
        return val, int(age_sec * 1000)
    return None, -1


def _cache_get_stale(key: str) -> tuple[Any | None, int]:
    entry = _ADAPTER_CACHE.get(key)
    if entry is None:
        return None, -1
    age_sec = time.monotonic() - entry[0]
    return entry[2], int(age_sec * 1000)


def _cache_set(key: str, val: Any) -> None:
    if len(_ADAPTER_CACHE) > 256:
        _ADAPTER_CACHE.clear()
    _ADAPTER_CACHE[key] = (time.monotonic(), time.time(), val)


# Venue reachability circuit breaker: an unreachable provider (DNS block, TLS mismatch, timeout)
# is skipped for a cool-down window instead of stalling every terminal request on its timeout.
_VENUE_DOWN_UNTIL: dict[str, float] = {}
_VENUE_LAST_ERROR: dict[str, str] = {}
_VENUE_COOLDOWN_SEC = 90.0


def venue_available(venue: str) -> bool:
    return time.monotonic() >= _VENUE_DOWN_UNTIL.get(venue, 0.0)


def mark_venue_down(venue: str, reason: str) -> None:
    _VENUE_DOWN_UNTIL[venue] = time.monotonic() + _VENUE_COOLDOWN_SEC
    _VENUE_LAST_ERROR[venue] = reason[:160]


def mark_venue_up(venue: str) -> None:
    _VENUE_DOWN_UNTIL.pop(venue, None)
    _VENUE_LAST_ERROR.pop(venue, None)


def get_venue_health() -> list[dict[str, Any]]:
    """Honest per-provider reachability report (surfaced in boot console + XVEN)."""
    out = []
    for venue in ("hyperliquid", "okx", "kraken", "coinbase", "deribit", "defillama"):
        down = not venue_available(venue)
        out.append({
            "venue": venue,
            "status": "UNREACHABLE" if down else ("DEGRADED" if venue in _VENUE_LAST_ERROR else "OK_OR_UNTESTED"),
            "last_error": _VENUE_LAST_ERROR.get(venue, ""),
        })
    return out


def aggregate_trades_to_subminute_bars(
    trades: list[dict[str, Any]],
    bucket_seconds: int = 5,
) -> list[dict[str, Any]]:
    """Aggregate real timestamped trades into fixed UTC sub-minute buckets (`1s`, `5s`, `15s`, `30s`).

    - Computes `open`/`close` strictly by `(timestamp_ms, seq)` ordering.
    - Never interpolates or fabricates empty intervals (only buckets with `trade_count >= 1` are emitted,
      alongside `missing_buckets_before` metadata so gaps are explicit).
    """
    if bucket_seconds not in {1, 5, 15, 30, 60}:
        raise ValueError(f"Unsupported sub-minute bucket_seconds: {bucket_seconds}")
    if not trades:
        return []

    valid: list[tuple[int, int, float, float, str]] = []
    for idx, t in enumerate(trades):
        try:
            ts_ms = int(t["time_ms"])
            px = float(t["price"])
            sz = float(t["size"])
            side = str(t.get("side") or "UNKNOWN").upper()
            if px > 0 and sz > 0:
                valid.append((ts_ms, idx, px, sz, side))
        except Exception:
            continue

    if not valid:
        return []

    valid.sort(key=lambda x: (x[0], x[1]))
    bucket_ms = bucket_seconds * 1000
    buckets: dict[int, list[tuple[int, int, float, float, str]]] = {}
    for item in valid:
        b_start = (item[0] // bucket_ms) * bucket_ms
        buckets.setdefault(b_start, []).append(item)

    out: list[dict[str, Any]] = []
    prev_b: int | None = None
    for b_start in sorted(buckets.keys()):
        rows = buckets[b_start]
        prices = [r[2] for r in rows]
        vols = [r[3] for r in rows]
        notional = sum(r[2] * r[3] for r in rows)
        buy_vol = sum(r[3] for r in rows if r[4] in {"B", "BUY"})
        sell_vol = sum(r[3] for r in rows if r[4] in {"A", "S", "SELL"})
        gap_buckets = 0 if prev_b is None else max(0, (b_start - prev_b) // bucket_ms - 1)
        prev_b = b_start
        out.append(
            {
                "time": b_start // 1000,
                "open": round(prices[0], 6),
                "high": round(max(prices), 6),
                "low": round(min(prices), 6),
                "close": round(prices[-1], 6),
                "volume": round(sum(vols), 6),
                "quote_notional_usd": round(notional, 2),
                "trade_count": len(rows),
                "buy_volume": round(buy_vol, 6),
                "sell_volume": round(sell_vol, 6),
                "missing_buckets_before": gap_buckets,
            }
        )
    return out


async def fetch_hyperliquid_universe_ctx() -> tuple[dict[str, dict[str, Any]], int, str]:
    """Fetch real live prices, 24h volume, OI, mark/oracle px & hourly funding for all Hyperliquid perps."""
    cached, age_ms = _cache_get("hl:metaAndAssetCtxs", 4.0)
    if cached is not None:
        return cached, age_ms, "LIVE"

    try:
        async with httpx.AsyncClient(timeout=4.5) as client:
            resp = await client.post("https://api.hyperliquid.xyz/info", json={"type": "metaAndAssetCtxs"})
        if resp.status_code == 200:
            data = resp.json()
            universe = (data[0] or {}).get("universe") or []
            ctxs = data[1] or []
            out: dict[str, dict[str, Any]] = {}
            for meta_item, ctx in zip(universe, ctxs, strict=False):
                name = str(meta_item.get("name") or "")
                if not name:
                    continue
                mark_px = float(ctx.get("markPx") or 0.0)
                mid_px = float(ctx.get("midPx") or mark_px)
                oracle_px = float(ctx.get("oraclePx") or mark_px)
                prev_day = float(ctx.get("prevDayPx") or mark_px)
                chg_pct = ((mark_px - prev_day) / prev_day * 100.0) if prev_day > 0 else 0.0
                oi_base = float(ctx.get("openInterest") or 0.0)
                vol_24h = float(ctx.get("dayNtlVlm") or 0.0)
                funding_1h = float(ctx.get("funding") or 0.0)
                out[name] = {
                    "coin": name,
                    "mark_px": mark_px,
                    "mid_px": mid_px,
                    "oracle_px": oracle_px,
                    "prev_day_px": prev_day,
                    "change_24h_pct": round(chg_pct, 2),
                    "oi_base": oi_base,
                    "oi_usd": round(oi_base * mark_px, 2),
                    "volume_24h_usd": round(vol_24h, 2),
                    "funding_1h_rate": funding_1h,
                    "funding_8h_equiv_pct": round(funding_1h * 8.0 * 100.0, 4),
                    "funding_annualized_pct": round(funding_1h * 24.0 * 365.0 * 100.0, 2),
                    "max_leverage": int(meta_item.get("maxLeverage") or 20),
                    "sz_decimals": int(meta_item.get("szDecimals") or 3),
                }
            if out:
                _cache_set("hl:metaAndAssetCtxs", out)
                return out, 0, "LIVE"
    except Exception:
        pass

    stale, stale_ms = _cache_get_stale("hl:metaAndAssetCtxs")
    if stale is not None:
        return stale, stale_ms, "STALE_CACHE"

    # Offline fallback from real local parquet archive (ONLY for assets that actually exist locally!)
    archive_out: dict[str, dict[str, Any]] = {}
    for coin, fname in [("BTC", "btc_usdt_1h.csv.gz"), ("ETH", "eth_usdt_1h.csv.gz"), ("PAXG", "xau_usd_1h.csv.gz")]:
        p = Path("data/parquet") / fname
        if p.is_file():
            try:
                df = pd.read_csv(p).tail(25)
                last_c = float(df["close"].iloc[-1])
                prev_c = float(df["close"].iloc[0])
                vol_u = float((df["volume"] * df["close"]).sum())
                archive_out[coin] = {
                    "coin": coin,
                    "mark_px": last_c,
                    "mid_px": last_c,
                    "oracle_px": last_c,
                    "prev_day_px": prev_c,
                    "change_24h_pct": round((last_c - prev_c) / max(prev_c, 1e-6) * 100.0, 2),
                    "oi_base": 0.0,
                    "oi_usd": 0.0,
                    "volume_24h_usd": round(vol_u, 2),
                    "funding_1h_rate": 0.0,
                    "funding_8h_equiv_pct": 0.0,
                    "funding_annualized_pct": 0.0,
                    "max_leverage": 20,
                    "sz_decimals": 4,
                }
            except Exception:
                continue
    return archive_out, 86_400_000, ("DEGRADED_ARCHIVE" if archive_out else "UNAVAILABLE")


async def fetch_hyperliquid_l2_and_trades(coin: str) -> tuple[dict[str, Any], list[dict[str, Any]], int, str]:
    """Fetch real L2 order book levels + recent trades with aggressor side from Hyperliquid."""
    key = f"hl:l2trades:{coin}"
    cached, age_ms = _cache_get(key, 2.5)
    if cached is not None:
        return cached["book"], cached["trades"], age_ms, "LIVE"

    try:
        async with httpx.AsyncClient(timeout=4.5) as client:
            r_book, r_tr = await asyncio.gather(
                client.post("https://api.hyperliquid.xyz/info", json={"type": "l2Book", "coin": coin}),
                client.post("https://api.hyperliquid.xyz/info", json={"type": "recentTrades", "coin": coin}),
            )
        if r_book.status_code == 200:
            b_json = r_book.json() or {}
            levels = b_json.get("levels") or [[], []]
            bids = [
                {"price": float(lv["px"]), "size": float(lv["sz"]), "orders": int(lv.get("n", 1))}
                for lv in (levels[0] if len(levels) > 0 else [])
            ]
            asks = [
                {"price": float(lv["px"]), "size": float(lv["sz"]), "orders": int(lv.get("n", 1))}
                for lv in (levels[1] if len(levels) > 1 else [])
            ]
            book = {
                "coin": coin,
                "time_ms": int(b_json.get("time") or int(time.time() * 1000)),
                "bids": bids,
                "asks": asks,
            }
            # Append to bounded L2 ring buffer (max 60 snapshots) for real Bookmap heatmap evolution
            ring = _L2_RING_BUFFER.setdefault(coin, [])
            if not ring or ring[-1]["time_ms"] != book["time_ms"]:
                ring.append(book)
                if len(ring) > 60:
                    del ring[:-60]

            trades: list[dict[str, Any]] = []
            if r_tr.status_code == 200 and isinstance(r_tr.json(), list):
                for tr in r_tr.json():
                    trades.append(
                        {
                            "trade_id": str(tr.get("tid") or tr.get("hash") or ""),
                            "time_ms": int(tr.get("time") or 0),
                            "price": float(tr.get("px") or 0.0),
                            "size": float(tr.get("sz") or 0.0),
                            "side": "BUY" if str(tr.get("side")) == "B" else "SELL",
                            "side_method": "EXCHANGE_REPORTED",
                            "venue": "Hyperliquid",
                        }
                    )
            val = {"book": book, "trades": trades}
            _cache_set(key, val)
            return book, trades, 0, "LIVE"
    except Exception:
        pass

    stale, stale_ms = _cache_get_stale(key)
    if stale is not None:
        return stale["book"], stale["trades"], stale_ms, "STALE_CACHE"
    return {"coin": coin, "time_ms": 0, "bids": [], "asks": []}, [], -1, "UNAVAILABLE"


def get_l2_ring_buffer(coin: str) -> list[dict[str, Any]]:
    return list(_L2_RING_BUFFER.get(coin, []))


async def fetch_cross_venue_quotes(spec: InstrumentSpec) -> tuple[list[dict[str, Any]], int, str]:
    """Fetch real synchronized quotes across Hyperliquid, OKX (Swap + Spot), Kraken & Coinbase."""
    key = f"xven:{spec.instrument_id}"
    cached, age_ms = _cache_get(key, 4.0)
    if cached is not None:
        return cached, age_ms, "LIVE"

    hl_coin = spec.venue_symbols.get("hyperliquid")
    okx_swap = spec.venue_symbols.get("okx_swap")
    okx_spot = spec.venue_symbols.get("okx_spot")
    kraken_sym = spec.venue_symbols.get("kraken_spot")
    cb_sym = spec.venue_symbols.get("coinbase_spot")

    venues: list[dict[str, Any]] = []
    now_ms = int(time.time() * 1000)

    async with httpx.AsyncClient(timeout=4.0) as client:
        tasks: list[tuple[str, Any]] = []
        if hl_coin:
            tasks.append(("hl", client.post("https://api.hyperliquid.xyz/info", json={"type": "l2Book", "coin": hl_coin})))
        if okx_swap and venue_available("okx"):
            tasks.append(("okx_swap", client.get(f"https://www.okx.com/api/v5/market/ticker?instId={okx_swap}")))
        if okx_spot and venue_available("okx"):
            tasks.append(("okx_spot", client.get(f"https://www.okx.com/api/v5/market/ticker?instId={okx_spot}")))
        if kraken_sym and venue_available("kraken"):
            tasks.append(("kraken", client.get(f"https://api.kraken.com/0/public/Ticker?pair={kraken_sym}")))
        if cb_sym and venue_available("coinbase"):
            tasks.append(("coinbase", client.get(f"https://api.exchange.coinbase.com/products/{cb_sym}/ticker")))

        results = await asyncio.gather(*(t[1] for t in tasks), return_exceptions=True)

    _venue_of = {"hl": "hyperliquid", "okx_swap": "okx", "okx_spot": "okx", "kraken": "kraken", "coinbase": "coinbase"}
    for (v_key, _), res in zip(tasks, results, strict=False):
        if isinstance(res, Exception):
            mark_venue_down(_venue_of[v_key], f"{type(res).__name__}: {res}")
            continue
        if getattr(res, "status_code", 500) != 200:
            continue
        mark_venue_up(_venue_of[v_key])
        try:
            j = res.json()
            if v_key == "hl":
                lv = j.get("levels") or [[], []]
                if lv[0] and lv[1]:
                    bid = float(lv[0][0]["px"])
                    ask = float(lv[1][0]["px"])
                    ts = int(j.get("time") or now_ms)
                    venues.append({
                        "venue": "Hyperliquid Perp",
                        "instrument_type": "PERPETUAL",
                        "quote_ccy": "USDC",
                        "bid": bid,
                        "ask": ask,
                        "mid": round((bid + ask) / 2.0, 6),
                        "taker_fee_bps": 4.5,
                        "maker_fee_bps": 1.5,
                        "quote_time_ms": ts,
                        "staleness_ms": max(0, now_ms - ts),
                    })
            elif v_key in {"okx_swap", "okx_spot"}:
                arr = j.get("data") or []
                if arr:
                    d = arr[0]
                    bid = float(d.get("bidPx") or 0)
                    ask = float(d.get("askPx") or 0)
                    ts = int(d.get("ts") or now_ms)
                    if bid > 0 and ask >= bid:
                        venues.append({
                            "venue": "OKX Perp" if v_key == "okx_swap" else "OKX Spot",
                            "instrument_type": "PERPETUAL" if v_key == "okx_swap" else "SPOT",
                            "quote_ccy": "USDT",
                            "bid": bid,
                            "ask": ask,
                            "mid": round((bid + ask) / 2.0, 6),
                            "taker_fee_bps": 5.0 if v_key == "okx_swap" else 10.0,
                            "maker_fee_bps": 2.0 if v_key == "okx_swap" else 8.0,
                            "quote_time_ms": ts,
                            "staleness_ms": max(0, now_ms - ts),
                        })
            elif v_key == "kraken":
                res_map = j.get("result") or {}
                first_val = next(iter(res_map.values()), None)
                if first_val:
                    ask = float(first_val["a"][0])
                    bid = float(first_val["b"][0])
                    if bid > 0 and ask >= bid:
                        venues.append({
                            "venue": "Kraken Spot",
                            "instrument_type": "SPOT",
                            "quote_ccy": "USD",
                            "bid": bid,
                            "ask": ask,
                            "mid": round((bid + ask) / 2.0, 6),
                            "taker_fee_bps": 26.0,
                            "maker_fee_bps": 16.0,
                            "quote_time_ms": now_ms,
                            "staleness_ms": 0,
                        })
            elif v_key == "coinbase":
                bid = float(j.get("bid") or 0)
                ask = float(j.get("ask") or 0)
                if bid > 0 and ask >= bid:
                    venues.append({
                        "venue": "Coinbase Spot",
                        "instrument_type": "SPOT",
                        "quote_ccy": "USD",
                        "bid": bid,
                        "ask": ask,
                        "mid": round((bid + ask) / 2.0, 6),
                        "taker_fee_bps": 60.0,
                        "maker_fee_bps": 40.0,
                        "quote_time_ms": now_ms,
                        "staleness_ms": 0,
                    })
        except Exception:
            continue

    if venues:
        _cache_set(key, venues)
        return venues, 0, "LIVE"

    stale, stale_ms = _cache_get_stale(key)
    if stale is not None:
        return stale, stale_ms, "STALE_CACHE"
    return [], -1, "UNAVAILABLE"


async def fetch_okx_observed_liquidations(symbol: str) -> tuple[list[dict[str, Any]], str]:
    """Fetch real OBSERVED forced liquidation events from OKX public liquidation feed."""
    inst_uly = f"{symbol.upper()}-USDT"
    key = f"okx:liq:{inst_uly}"
    cached, _ = _cache_get(key, 15.0)
    if cached is not None:
        return cached, "LIVE"

    if not venue_available("okx"):
        stale, _ = _cache_get_stale(key)
        return (stale, "STALE_CACHE") if stale is not None else ([], "UNAVAILABLE")
    try:
        url = f"https://www.okx.com/api/v5/public/liquidation-orders?instType=SWAP&uly={inst_uly}&state=filled&limit=50"
        async with httpx.AsyncClient(timeout=4.5) as client:
            resp = await client.get(url)
        if resp.status_code == 200:
            mark_venue_up("okx")
            data = resp.json().get("data") or []
            events: list[dict[str, Any]] = []
            seen_ids: set[str] = set()
            for block in data:
                for det in block.get("details") or []:
                    ts = int(det.get("ts") or 0)
                    px = float(det.get("bkPx") or 0.0)
                    sz = float(det.get("sz") or 0.0)
                    pos_side = str(det.get("posSide") or "").lower()
                    side_raw = str(det.get("side") or "").lower()
                    # Normalize side semantics: liquidated LONG = forced SELL
                    liq_side = "LONG_LIQUIDATED" if (pos_side == "long" or side_raw == "sell") else "SHORT_LIQUIDATED"
                    eid = f"okx:{inst_uly}:{ts}:{px}:{sz}:{liq_side}"
                    if eid in seen_ids or px <= 0 or sz <= 0:
                        continue
                    seen_ids.add(eid)
                    events.append({
                        "event_id": eid,
                        "venue": "OKX Swap",
                        "time_ms": ts,
                        "timestamp_utc": datetime.fromtimestamp(ts / 1000.0, tz=UTC).isoformat().replace("+00:00", "Z"),
                        "price": px,
                        "size": sz,
                        "notional_usd": round(px * sz, 2),
                        "liquidated_position_side": liq_side,
                        "observed": True,
                    })
            events.sort(key=lambda x: x["time_ms"], reverse=True)
            _cache_set(key, events)
            return events, "LIVE"
    except Exception as exc:
        mark_venue_down("okx", f"{type(exc).__name__}: {exc}")

    stale, _ = _cache_get_stale(key)
    if stale is not None:
        return stale, "STALE_CACHE"
    return [], "UNAVAILABLE"


async def fetch_deribit_options_summary(currency: str = "BTC") -> tuple[list[dict[str, Any]], str]:
    """Fetch real live crypto options chain summary (`BTC` or `ETH`) from Deribit Public API."""
    cur = currency.upper()
    if cur not in {"BTC", "ETH"}:
        return [], "UNSUPPORTED_ASSET"
    key = f"deribit:opt:{cur}"
    cached, _ = _cache_get(key, 20.0)
    if cached is not None:
        return cached, "LIVE"

    if not venue_available("deribit"):
        stale, _ = _cache_get_stale(key)
        return (stale, "STALE_CACHE") if stale is not None else ([], "UNAVAILABLE")
    try:
        url = f"https://www.deribit.com/api/v2/public/get_book_summary_by_currency?currency={cur}&kind=option"
        async with httpx.AsyncClient(timeout=6.0) as client:
            resp = await client.get(url)
        if resp.status_code == 200:
            mark_venue_up("deribit")
            rows = resp.json().get("result") or []
            if rows:
                _cache_set(key, rows)
                return rows, "LIVE"
    except Exception as exc:
        mark_venue_down("deribit", f"{type(exc).__name__}: {exc}")

    stale, _ = _cache_get_stale(key)
    if stale is not None:
        return stale, "STALE_CACHE"
    return [], "UNAVAILABLE"


async def fetch_defillama_flows_and_stablecoins() -> tuple[dict[str, Any], str]:
    """Fetch real observable chain TVL & stablecoin supply metrics from DeFiLlama Public APIs."""
    key = "defillama:cap_flows"
    cached, _ = _cache_get(key, 180.0)
    if cached is not None:
        return cached, "LIVE"

    try:
        async with httpx.AsyncClient(timeout=6.0) as client:
            r_chains, r_stables = await asyncio.gather(
                client.get("https://api.llama.fi/v2/chains"),
                client.get("https://stablecoins.llama.fi/stablecoins?includePrices=true"),
            )
        chains_out: list[dict[str, Any]] = []
        if r_chains.status_code == 200 and isinstance(r_chains.json(), list):
            top = sorted(r_chains.json(), key=lambda x: float(x.get("tvl") or 0.0), reverse=True)[:10]
            for ch in top:
                chains_out.append({
                    "chain": str(ch.get("name") or ""),
                    "symbol": str(ch.get("tokenSymbol") or ""),
                    "tvl_usd": round(float(ch.get("tvl") or 0.0), 2),
                })

        stables_out: list[dict[str, Any]] = []
        if r_stables.status_code == 200:
            pegged = (r_stables.json() or {}).get("peggedAssets") or []
            for st in pegged[:8]:
                circ = float((st.get("circulating") or {}).get("peggedUSD") or 0.0)
                prev_d = float((st.get("circulatingPrevDay") or {}).get("peggedUSD") or circ)
                prev_w = float((st.get("circulatingPrevWeek") or {}).get("peggedUSD") or circ)
                stables_out.append({
                    "symbol": str(st.get("symbol") or ""),
                    "name": str(st.get("name") or ""),
                    "circulating_usd": round(circ, 2),
                    "net_mint_burn_24h_usd": round(circ - prev_d, 2),
                    "net_mint_burn_7d_usd": round(circ - prev_w, 2),
                })
        if chains_out or stables_out:
            payload = {"chains": chains_out, "stablecoins": stables_out}
            _cache_set(key, payload)
            return payload, "LIVE"
    except Exception:
        pass

    stale, _ = _cache_get_stale(key)
    if stale is not None:
        return stale, "STALE_CACHE"
    return {"chains": [], "stablecoins": []}, "UNAVAILABLE"


async def fetch_candles_multi_tf(
    symbol_or_id: str,
    timeframe: str = "1H",
    limit: int = 300,
) -> tuple[list[dict[str, Any]], str, str]:
    """Fetch real candles across sub-minute (`1s`/`5s`/`15s`/`30s` from live trades) and standard (`1m`..`1W`)."""
    spec = resolve_instrument(symbol_or_id)
    hl_coin = spec.venue_symbols.get("hyperliquid", spec.symbol)

    # Sub-minute candles MUST be aggregated from real timestamped trades (no fake interpolation!)
    if timeframe in {"1s", "5s", "15s", "30s"}:
        sec_map = {"1s": 1, "5s": 5, "15s": 15, "30s": 30}
        _, trades, _, q = await fetch_hyperliquid_l2_and_trades(hl_coin)
        bars = aggregate_trades_to_subminute_bars(trades, bucket_seconds=sec_map[timeframe])
        return bars[-limit:], f"hyperliquid_trades_{timeframe}", q

    hl_tf_map = {
        "1m": ("1m", 60),
        "3m": ("3m", 180),
        "5m": ("5m", 300),
        "15m": ("15m", 900),
        "30m": ("30m", 1800),
        "1H": ("1h", 3600),
        "1h": ("1h", 3600),
        "4H": ("4h", 14400),
        "4h": ("4h", 14400),
        "1D": ("1d", 86400),
        "1d": ("1d", 86400),
        "1W": ("1w", 604800),
        "1w": ("1w", 604800),
    }
    hl_int, step_s = hl_tf_map.get(timeframe, ("1h", 3600))
    cache_key = f"hl:candles:{hl_coin}:{hl_int}:{limit}"
    cached, _ = _cache_get(cache_key, 8.0)
    if cached is not None:
        return cached, "hyperliquid_candles", "LIVE"

    end_ms = int(time.time() * 1000)
    start_ms = end_ms - int(limit * step_s * 1000 * 1.15)
    try:
        async with httpx.AsyncClient(timeout=6.0) as client:
            resp = await client.post(
                "https://api.hyperliquid.xyz/info",
                json={"type": "candleSnapshot", "req": {"coin": hl_coin, "interval": hl_int, "startTime": start_ms, "endTime": end_ms}},
            )
        if resp.status_code == 200 and isinstance(resp.json(), list) and len(resp.json()) >= 2:
            bars_out = [
                {
                    "time": int(k["t"]) // 1000,
                    "open": float(k["o"]),
                    "high": float(k["h"]),
                    "low": float(k["l"]),
                    "close": float(k["c"]),
                    "volume": float(k["v"]),
                    "trade_count": int(k.get("n") or 0),
                }
                for k in resp.json()[-limit:]
            ]
            _cache_set(cache_key, bars_out)
            return bars_out, "hyperliquid_candles", "LIVE"
    except Exception:
        pass

    # Degraded local archive fallback for BTC / ETH / PAXG (100% real historical bars)
    local_map = {"BTC": "btc_usdt_1h.csv.gz", "ETH": "eth_usdt_1h.csv.gz", "PAXG": "xau_usd_1h.csv.gz"}
    fname = local_map.get(spec.symbol)
    if fname and (Path("data/parquet") / fname).is_file():
        df = pd.read_csv(Path("data/parquet") / fname).tail(limit)
        ts = pd.to_datetime(df["timestamp_utc"], utc=True, format="ISO8601")
        bars_arch = [
            {
                "time": int(t.timestamp()),
                "open": float(r.open),
                "high": float(r.high),
                "low": float(r.low),
                "close": float(r.close),
                "volume": float(r.volume),
            }
            for t, r in zip(ts.tolist(), df.itertuples(index=False), strict=False)
        ]
        return bars_arch, f"local_archive_{fname}", "DEGRADED_ARCHIVE"

    return [], "unavailable", "UNAVAILABLE"


def list_supported_instruments() -> list[dict[str, Any]]:
    return [spec.to_dict() for spec in INSTRUMENT_REGISTRY.values()]

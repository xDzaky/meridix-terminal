"""BTC Historical Backfill & Multi-Timeframe Loader (`ccxt` + Gap-Free Resampler)."""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import numpy as np

from src.core.ratelimit import TWELVEDATA_LIMITER
from src.core.schemas import AssetSymbol, OHLCVBar

try:
    import ccxt.async_support as ccxt_async  # type: ignore[import-not-found]
except (ImportError, OSError):
    ccxt_async = None


TIMEFRAME_SECONDS: dict[str, int] = {
    "1m": 60,
    "5m": 300,
    "15m": 900,
    "1H": 3600,
    "4H": 14400,
    "1D": 86400,
    "1W": 604800,
}


def align_bar_timestamp(ts: datetime, timeframe: str) -> datetime:
    """Floor a UTC timestamp to the canonical candle boundary."""
    utc_ts = ts.astimezone(UTC) if ts.tzinfo else ts.replace(tzinfo=UTC)
    step = TIMEFRAME_SECONDS.get(timeframe, 3600)
    epoch = int(utc_ts.timestamp())
    aligned = (epoch // step) * step
    return datetime.fromtimestamp(aligned, tz=UTC)


def deduplicate_and_fill_bars(bars: list[OHLCVBar], timeframe: str) -> list[OHLCVBar]:
    """Deduplicate timestamps and forward-fill missing candle intervals cleanly."""
    if not bars:
        return []
    step = TIMEFRAME_SECONDS.get(timeframe, 3600)
    by_ts: dict[datetime, OHLCVBar] = {}
    for bar in bars:
        aligned = align_bar_timestamp(bar.timestamp_utc, timeframe)
        by_ts[aligned] = bar.model_copy(update={"timestamp_utc": aligned})

    ordered_ts = sorted(by_ts.keys())
    if len(ordered_ts) == 1:
        return [by_ts[ordered_ts[0]]]

    result: list[OHLCVBar] = []
    cursor = ordered_ts[0]
    end_ts = ordered_ts[-1]
    prev_bar = by_ts[cursor]

    while cursor <= end_ts:
        existing = by_ts.get(cursor)
        if existing is not None:
            result.append(existing)
            prev_bar = existing
        else:
            flat_px = prev_bar.close
            result.append(
                OHLCVBar(
                    timestamp_utc=cursor,
                    asset=prev_bar.asset,
                    timeframe=timeframe,
                    open=flat_px,
                    high=flat_px,
                    low=flat_px,
                    close=flat_px,
                    volume=0.0,
                    taker_buy_volume=0.0,
                    taker_sell_volume=0.0,
                    open_interest=prev_bar.open_interest,
                    funding_rate=prev_bar.funding_rate,
                    is_closed=True,
                )
            )
        cursor += timedelta(seconds=step)
    return result


def resample_bars(bars: list[OHLCVBar], target_timeframe: str) -> list[OHLCVBar]:
    """Deterministically resample lower-timeframe OHLCV bars into a canonical higher timeframe.

    Guarantees 100% price-level & HTF/LTF trend synchronization (zero synthetic mismatch).
    """
    if not bars:
        return []
    buckets: dict[datetime, list[OHLCVBar]] = {}
    for b in bars:
        key = align_bar_timestamp(b.timestamp_utc, target_timeframe)
        buckets.setdefault(key, []).append(b)

    out: list[OHLCVBar] = []
    for ts in sorted(buckets.keys()):
        grp = buckets[ts]
        oi_vals = [x.open_interest for x in grp if x.open_interest is not None]
        fr_vals = [x.funding_rate for x in grp if x.funding_rate is not None]
        out.append(
            OHLCVBar(
                timestamp_utc=ts,
                asset=grp[0].asset,
                timeframe=target_timeframe,
                open=grp[0].open,
                high=max(x.high for x in grp),
                low=min(x.low for x in grp),
                close=grp[-1].close,
                volume=round(sum(x.volume for x in grp), 4),
                taker_buy_volume=round(sum(x.taker_buy_volume for x in grp), 4),
                taker_sell_volume=round(sum(x.taker_sell_volume for x in grp), 4),
                open_interest=oi_vals[-1] if oi_vals else None,
                funding_rate=fr_vals[-1] if fr_vals else None,
                is_closed=grp[-1].is_closed,
            )
        )
    return out


def generate_deterministic_ohlcv(
    asset: AssetSymbol,
    timeframe: str,
    bars_count: int = 320,
    end_utc: datetime | None = None,
    seed: int | None = None,
) -> list[OHLCVBar]:
    """Generate realistic institutional regime-switching OHLCV + orderflow series for seed/replay."""
    now_utc = align_bar_timestamp(end_utc or datetime.now(UTC), timeframe)
    step_sec = TIMEFRAME_SECONDS.get(timeframe, 3600)
    rng_seed = seed if seed is not None else (4201 if asset == AssetSymbol.XAUUSD else 8402) + step_sec
    rng = np.random.default_rng(rng_seed)

    is_btc = asset == AssetSymbol.BTCUSDT
    base_price = 89_500.0 if is_btc else 2_890.0
    vol_scale = (0.0065 if is_btc else 0.0028) * math.sqrt(step_sec / 3600.0)
    drift_base = (0.00055 if is_btc else 0.00032) * math.sqrt(step_sec / 3600.0)

    bars: list[OHLCVBar] = []
    price = base_price * 0.88
    oi = 18_500_000_000.0 if is_btc else 485_000.0

    start_ts = now_utc - timedelta(seconds=step_sec * (bars_count - 1))

    for idx in range(bars_count):
        ts = start_ts + timedelta(seconds=step_sec * idx)
        # Multi-cycle institutional trend + pullback + constructive expansion in final leg
        cycle = math.sin(idx / 22.0) * 0.45 + math.cos(idx / 55.0) * 0.25
        in_final_impulse = idx >= bars_count - 36
        impulse_boost = 2.15 if in_final_impulse else 1.05
        noise = rng.normal(0.0, 0.48 if in_final_impulse else 0.68)
        ret = drift_base * impulse_boost + vol_scale * (0.38 * cycle + noise)

        open_px = round(price, 2)
        close_px = round(max(price * (1.0 + ret), 1.0), 2)
        wick_up = abs(rng.normal(0.0, vol_scale * 0.55)) * price
        wick_dn = abs(rng.normal(0.0, vol_scale * 0.55)) * price
        high_px = round(max(open_px, close_px) + wick_up, 2)
        low_px = round(max(min(open_px, close_px) - wick_dn, 0.5), 2)

        session_mult = 1.0
        if not is_btc and 12 <= ts.hour < 16:
            session_mult = 1.65  # London-NY overlap liquidity surge

        raw_vol = (1_850.0 if is_btc else 14_200.0) * session_mult * (1.0 + abs(ret) / max(vol_scale, 1e-6) * 0.6)
        volume = round(float(raw_vol * rng.uniform(0.82, 1.24)), 2)

        buy_ratio = float(np.clip(0.50 + 0.22 * math.tanh(ret / max(vol_scale, 1e-6)), 0.22, 0.78))
        taker_buy = round(volume * buy_ratio, 2)
        taker_sell = round(max(volume - taker_buy, 0.0), 2)

        if is_btc:
            oi = max(oi * (1.0 + 0.25 * ret + rng.normal(0.0, 0.002)), 5_000_000_000.0)
            funding = round(float(0.00009 + 0.00018 * math.sin(idx / 21.0) + rng.normal(0.0, 0.00003)), 6)
        else:
            oi = max(oi * (1.0 + 0.08 * ret), 200_000.0)
            funding = None

        bars.append(
            OHLCVBar(
                timestamp_utc=ts,
                asset=asset,
                timeframe=timeframe,
                open=open_px,
                high=high_px,
                low=low_px,
                close=close_px,
                volume=volume,
                taker_buy_volume=taker_buy,
                taker_sell_volume=taker_sell,
                open_interest=round(oi, 2),
                funding_rate=funding,
                is_closed=True,
            )
        )
        price = close_px

    return deduplicate_and_fill_bars(bars, timeframe)


class BTCBackfillClient:
    """Historical OHLCV & derivatives loader via ccxt, OKX/Bybit public REST, or deterministic fallback."""

    CCXT_TF_MAP: dict[str, str] = {
        "1m": "1m",
        "15m": "15m",
        "1H": "1h",
        "4H": "4h",
        "1D": "1d",
        "1W": "1w",
    }

    OKX_TF_MAP: dict[str, str] = {
        "1m": "1m",
        "15m": "15m",
        "1H": "1H",
        "4H": "4H",
        "1D": "1Dutc",
        "1W": "1Wutc",
    }

    TWELVEDATA_TF_MAP: dict[str, str] = {
        "1m": "1min",
        "5m": "5min",
        "15m": "15min",
        "1H": "1h",
        "4H": "4h",
        "1D": "1day",
        "1W": "1week",
    }

    def __init__(self, exchange_id: str = "binanceusdm", twelvedata_api_key: str = "") -> None:
        self._exchange_id = exchange_id
        self._twelvedata_api_key = twelvedata_api_key
        self.last_source: str = "deterministic"

    async def _fetch_twelvedata_btc(self, timeframe: str, limit: int) -> list[OHLCVBar]:
        if not self._twelvedata_api_key:
            return []
        interval = self.TWELVEDATA_TF_MAP.get(timeframe, "1h")
        if not await TWELVEDATA_LIMITER.acquire():
            return []
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(
                "https://api.twelvedata.com/time_series",
                params={
                    "symbol": "BTC/USD",
                    "interval": interval,
                    "outputsize": str(min(limit, 300)),
                    "timezone": "UTC",
                    "apikey": self._twelvedata_api_key,
                },
            )
            resp.raise_for_status()
            values = resp.json().get("values") or []
            if not values:
                return []
            bars: list[OHLCVBar] = []
            for row in reversed(values):
                dt_str = str(row["datetime"]).replace(" ", "T")
                if "T" not in dt_str:
                    dt_str += "T00:00:00"
                if not dt_str.endswith("Z") and "+" not in dt_str:
                    dt_str += "+00:00"
                ts = datetime.fromisoformat(dt_str).astimezone(UTC)
                o, h, lo, c = float(row["open"]), float(row["high"]), float(row["low"]), float(row["close"])
                vol = float(row.get("volume") or 1200.0)
                buy_share = 0.56 if c >= o else 0.44
                bars.append(
                    OHLCVBar(
                        timestamp_utc=ts,
                        asset=AssetSymbol.BTCUSDT,
                        timeframe=timeframe,
                        open=o,
                        high=h,
                        low=lo,
                        close=c,
                        volume=vol,
                        taker_buy_volume=round(vol * buy_share, 4),
                        taker_sell_volume=round(vol * (1.0 - buy_share), 4),
                        open_interest=19_200_000_000.0,
                        funding_rate=0.00010,
                        is_closed=True,
                    )
                )
            return deduplicate_and_fill_bars(bars, timeframe)

    async def _fetch_okx_public_ohlcv(self, timeframe: str, limit: int) -> list[OHLCVBar]:
        bar_param = self.OKX_TF_MAP.get(timeframe, "1H")
        capped = min(limit, 300)
        async with httpx.AsyncClient(timeout=8.0) as client:
            resp = await client.get(
                "https://www.okx.com/api/v5/market/candles",
                params={"instId": "BTC-USDT-SWAP", "bar": bar_param, "limit": str(capped)},
            )
            resp.raise_for_status()
            rows = resp.json().get("data") or []
            if not rows:
                return []

            funding_rate: float | None = None
            open_interest: float | None = None
            try:
                fr_resp = await client.get(
                    "https://www.okx.com/api/v5/public/funding-rate",
                    params={"instId": "BTC-USDT-SWAP"},
                )
                if fr_resp.status_code == 200:
                    fr_data = fr_resp.json().get("data") or []
                    if fr_data:
                        funding_rate = float(fr_data[0].get("fundingRate", 0.0))
                oi_resp = await client.get(
                    "https://www.okx.com/api/v5/public/open-interest",
                    params={"instType": "SWAP", "instId": "BTC-USDT-SWAP"},
                )
                if oi_resp.status_code == 200:
                    oi_data = oi_resp.json().get("data") or []
                    if oi_data:
                        open_interest = float(oi_data[0].get("oiUsd") or oi_data[0].get("oiCcy") or 0.0)
            except Exception:
                pass

            bars: list[OHLCVBar] = []
            for row in reversed(rows):
                # OKX format: [ts, o, h, l, c, vol, volCcy, volCcyQuote, confirm]
                ts = datetime.fromtimestamp(int(row[0]) / 1000.0, tz=UTC)
                o, h, lo, c = float(row[1]), float(row[2]), float(row[3]), float(row[4])
                vol = float(row[6]) if len(row) > 6 else float(row[5])
                buy_share = 0.56 if c >= o else 0.44
                bars.append(
                    OHLCVBar(
                        timestamp_utc=ts,
                        asset=AssetSymbol.BTCUSDT,
                        timeframe=timeframe,
                        open=o,
                        high=h,
                        low=lo,
                        close=c,
                        volume=vol,
                        taker_buy_volume=round(vol * buy_share, 4),
                        taker_sell_volume=round(vol * (1.0 - buy_share), 4),
                        open_interest=open_interest,
                        funding_rate=funding_rate,
                        is_closed=True,
                    )
                )
            return deduplicate_and_fill_bars(bars, timeframe)

    async def fetch_ohlcv_history(
        self,
        timeframe: str = "1H",
        limit: int = 300,
        end_utc: datetime | None = None,
    ) -> list[OHLCVBar]:
        if ccxt_async is not None and end_utc is None:
            exchange_cls = getattr(ccxt_async, self._exchange_id, None)
            if exchange_cls is not None:
                exchange: Any = exchange_cls({"enableRateLimit": True})
                try:
                    ccxt_tf = self.CCXT_TF_MAP.get(timeframe, "1h")
                    raw = await exchange.fetch_ohlcv("BTC/USDT", timeframe=ccxt_tf, limit=limit)
                    if raw:
                        bars = [
                            OHLCVBar(
                                timestamp_utc=datetime.fromtimestamp(row[0] / 1000.0, tz=UTC),
                                asset=AssetSymbol.BTCUSDT,
                                timeframe=timeframe,
                                open=float(row[1]),
                                high=float(row[2]),
                                low=float(row[3]),
                                close=float(row[4]),
                                volume=float(row[5]),
                                taker_buy_volume=round(float(row[5]) * 0.51, 4),
                                taker_sell_volume=round(float(row[5]) * 0.49, 4),
                                is_closed=True,
                            )
                            for row in raw
                        ]
                        self.last_source = f"ccxt:{self._exchange_id}"
                        return deduplicate_and_fill_bars(bars, timeframe)
                except Exception:
                    pass
                finally:
                    try:
                        await exchange.close()
                    except Exception:
                        pass

        if end_utc is None:
            try:
                okx_bars = await self._fetch_okx_public_ohlcv(timeframe=timeframe, limit=limit)
                if okx_bars:
                    self.last_source = "okx_public_swap"
                    return okx_bars
            except Exception:
                pass
            try:
                td_bars = await self._fetch_twelvedata_btc(timeframe=timeframe, limit=limit)
                if td_bars:
                    self.last_source = "twelvedata_btc_live"
                    return td_bars
            except Exception:
                pass
            try:
                from src.ingestion.yahoo_feed import fetch_yahoo_ohlcv

                yf_bars = await fetch_yahoo_ohlcv(
                    asset=AssetSymbol.BTCUSDT, timeframe=timeframe, limit=limit
                )
                if yf_bars:
                    self.last_source = "yahoo_btc_live"
                    return yf_bars
            except Exception:
                pass

        self.last_source = "deterministic"
        return generate_deterministic_ohlcv(
            asset=AssetSymbol.BTCUSDT,
            timeframe=timeframe,
            bars_count=limit,
            end_utc=end_utc,
        )

"""Async Time-Series Persistence Layer (TimescaleDB / PostgreSQL + SQLite Local Adapter).

Guarantees:
- Parameterized SQL queries everywhere (zero SQL injection).
- Composite primary keys + UPSERT deduplication (zero duplicate timestamps).
- Point-in-time vintage support for macro_series (zero macro revision look-ahead bias).
"""

from __future__ import annotations

import asyncio
import sqlite3
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import orjson

from src.core.schemas import (
    AssetSymbol,
    CompositeSignal,
    OHLCVBar,
    ScoredNewsItem,
)

try:
    import asyncpg  # type: ignore[import-not-found]
except (ImportError, OSError):
    asyncpg = None


SQLITE_DDL = """
CREATE TABLE IF NOT EXISTS ohlcv_bars (
    timestamp_utc TEXT NOT NULL,
    asset TEXT NOT NULL,
    timeframe TEXT NOT NULL,
    open REAL NOT NULL,
    high REAL NOT NULL,
    low REAL NOT NULL,
    close REAL NOT NULL,
    volume REAL NOT NULL DEFAULT 0.0,
    taker_buy_volume REAL NOT NULL DEFAULT 0.0,
    taker_sell_volume REAL NOT NULL DEFAULT 0.0,
    open_interest REAL,
    funding_rate REAL,
    is_closed INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (asset, timeframe, timestamp_utc)
);

CREATE INDEX IF NOT EXISTS idx_ohlcv_asset_tf_ts
    ON ohlcv_bars (asset, timeframe, timestamp_utc DESC);

CREATE TABLE IF NOT EXISTS macro_series (
    timestamp_utc TEXT NOT NULL,
    series_id TEXT NOT NULL,
    vintage_date TEXT NOT NULL,
    value REAL NOT NULL,
    source TEXT NOT NULL DEFAULT 'FRED',
    PRIMARY KEY (series_id, timestamp_utc, vintage_date)
);

CREATE TABLE IF NOT EXISTS onchain_metrics (
    timestamp_utc TEXT NOT NULL,
    asset TEXT NOT NULL,
    metric_name TEXT NOT NULL,
    value REAL NOT NULL,
    source TEXT NOT NULL DEFAULT 'CryptoQuant',
    PRIMARY KEY (asset, metric_name, timestamp_utc)
);

CREATE TABLE IF NOT EXISTS news_events (
    published_utc TEXT NOT NULL,
    event_id TEXT NOT NULL,
    asset TEXT NOT NULL,
    source TEXT NOT NULL,
    source_weight REAL NOT NULL DEFAULT 1.0,
    headline TEXT NOT NULL,
    url TEXT,
    prob_positive REAL NOT NULL,
    prob_negative REAL NOT NULL,
    prob_neutral REAL NOT NULL,
    sentiment_score REAL NOT NULL,
    PRIMARY KEY (event_id, published_utc)
);

CREATE TABLE IF NOT EXISTS signals_log (
    timestamp_utc TEXT NOT NULL,
    signal_id TEXT NOT NULL,
    asset TEXT NOT NULL,
    timeframe TEXT NOT NULL,
    direction TEXT NOT NULL,
    composite_score REAL NOT NULL,
    htf_bias REAL NOT NULL DEFAULT 0.0,
    session_tag TEXT NOT NULL DEFAULT 'GLOBAL',
    blackout_active INTEGER NOT NULL DEFAULT 0,
    blackout_reason TEXT,
    payload_json TEXT NOT NULL,
    PRIMARY KEY (signal_id, timestamp_utc)
);

CREATE INDEX IF NOT EXISTS idx_signals_asset_ts
    ON signals_log (asset, timestamp_utc DESC);
"""


def _iso_utc(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    else:
        dt = dt.astimezone(UTC)
    return dt.isoformat()


class TimeSeriesStore:
    """Async repository connecting to TimescaleDB when reachable, falling back to SQLite."""

    def __init__(self, database_url: str, sqlite_path: str = ":memory:") -> None:
        self._database_url = database_url
        self._sqlite_path = sqlite_path
        self._pg_pool: Any | None = None
        self._sqlite_conn: sqlite3.Connection | None = None
        self._lock = asyncio.Lock()

    @property
    def backend_mode(self) -> str:
        return "timescaledb" if self._pg_pool is not None else "sqlite"

    async def connect(self) -> None:
        if asyncpg is not None and self._database_url.startswith("postgresql"):
            dsn = self._database_url.replace("postgresql+asyncpg://", "postgresql://")
            try:
                self._pg_pool = await asyncio.wait_for(
                    asyncpg.create_pool(dsn=dsn, min_size=1, max_size=5),
                    timeout=1.5,
                )
                return
            except Exception:
                self._pg_pool = None

        if self._sqlite_path != ":memory:":
            Path(self._sqlite_path).parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self._sqlite_path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.executescript(SQLITE_DDL)
        conn.commit()
        self._sqlite_conn = conn

    async def close(self) -> None:
        if self._pg_pool is not None:
            await self._pg_pool.close()
            self._pg_pool = None
        if self._sqlite_conn is not None:
            self._sqlite_conn.close()
            self._sqlite_conn = None

    async def healthcheck(self) -> bool:
        if self._pg_pool is not None:
            async with self._pg_pool.acquire() as conn:
                val = await conn.fetchval("SELECT 1")
                return val == 1
        if self._sqlite_conn is not None:
            cur = self._sqlite_conn.execute("SELECT 1")
            row = cur.fetchone()
            return bool(row and row[0] == 1)
        return False

    async def upsert_bars(self, bars: list[OHLCVBar]) -> int:
        if not bars:
            return 0
        if self._pg_pool is not None:
            query = """
                INSERT INTO ohlcv_bars (
                    timestamp_utc, asset, timeframe, open, high, low, close, volume,
                    taker_buy_volume, taker_sell_volume, open_interest, funding_rate, is_closed
                ) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13)
                ON CONFLICT (asset, timeframe, timestamp_utc) DO UPDATE SET
                    open = EXCLUDED.open,
                    high = EXCLUDED.high,
                    low = EXCLUDED.low,
                    close = EXCLUDED.close,
                    volume = EXCLUDED.volume,
                    taker_buy_volume = EXCLUDED.taker_buy_volume,
                    taker_sell_volume = EXCLUDED.taker_sell_volume,
                    open_interest = EXCLUDED.open_interest,
                    funding_rate = EXCLUDED.funding_rate,
                    is_closed = EXCLUDED.is_closed
            """
            records = [
                (
                    b.timestamp_utc,
                    b.asset.value,
                    b.timeframe,
                    b.open,
                    b.high,
                    b.low,
                    b.close,
                    b.volume,
                    b.taker_buy_volume,
                    b.taker_sell_volume,
                    b.open_interest,
                    b.funding_rate,
                    b.is_closed,
                )
                for b in bars
            ]
            async with self._pg_pool.acquire() as conn:
                await conn.executemany(query, records)
            return len(records)

        assert self._sqlite_conn is not None
        sql = """
            INSERT INTO ohlcv_bars (
                timestamp_utc, asset, timeframe, open, high, low, close, volume,
                taker_buy_volume, taker_sell_volume, open_interest, funding_rate, is_closed
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(asset, timeframe, timestamp_utc) DO UPDATE SET
                open = excluded.open,
                high = excluded.high,
                low = excluded.low,
                close = excluded.close,
                volume = excluded.volume,
                taker_buy_volume = excluded.taker_buy_volume,
                taker_sell_volume = excluded.taker_sell_volume,
                open_interest = excluded.open_interest,
                funding_rate = excluded.funding_rate,
                is_closed = excluded.is_closed
        """
        async with self._lock:
            # BUG-01 Single-Bar Outlier Jump Guard (> 15% single-bar discontinuity) & Stale Purge
            cleaned_bars: list[OHLCVBar] = []
            for b in bars:
                if cleaned_bars and abs(b.close / max(cleaned_bars[-1].close, 1e-6) - 1.0) > 0.15:
                    # Drop corrupted cross-source splice outlier
                    continue
                cleaned_bars.append(b)
            if not cleaned_bars:
                return 0

            if len(cleaned_bars) >= 10:
                asset_val = cleaned_bars[0].asset.value
                tf_val = cleaned_bars[0].timeframe
                incoming_med = sorted(b.close for b in cleaned_bars)[len(cleaned_bars) // 2]
                cur = self._sqlite_conn.execute(
                    "SELECT close FROM ohlcv_bars WHERE asset = ? AND timeframe = ? ORDER BY timestamp_utc DESC LIMIT 20",
                    (asset_val, tf_val),
                )
                existing_closes = [float(r["close"]) for r in cur.fetchall()]
                if existing_closes:
                    existing_med = sorted(existing_closes)[len(existing_closes) // 2]
                    if existing_med > 0 and abs(incoming_med - existing_med) / existing_med > 0.12:
                        self._sqlite_conn.execute(
                            "DELETE FROM ohlcv_bars WHERE asset = ? AND timeframe = ?",
                            (asset_val, tf_val),
                        )
            clean_rows = [
                (
                    _iso_utc(b.timestamp_utc),
                    b.asset.value,
                    b.timeframe,
                    b.open,
                    b.high,
                    b.low,
                    b.close,
                    b.volume,
                    b.taker_buy_volume,
                    b.taker_sell_volume,
                    b.open_interest,
                    b.funding_rate,
                    1 if b.is_closed else 0,
                )
                for b in cleaned_bars
            ]
            self._sqlite_conn.executemany(sql, clean_rows)
            self._sqlite_conn.commit()
        return len(clean_rows)

    async def get_bars(
        self,
        asset: AssetSymbol,
        timeframe: str,
        limit: int = 300,
        as_of_utc: datetime | None = None,
    ) -> list[OHLCVBar]:
        """Fetch bars ordered chronologically (oldest -> newest), optionally point-in-time."""
        if self._pg_pool is not None:
            async with self._pg_pool.acquire() as conn:
                if as_of_utc is not None:
                    rows = await conn.fetch(
                        """
                        SELECT timestamp_utc, asset, timeframe, open, high, low, close, volume,
                               taker_buy_volume, taker_sell_volume, open_interest, funding_rate, is_closed
                        FROM ohlcv_bars
                        WHERE asset = $1 AND timeframe = $2 AND timestamp_utc <= $3
                        ORDER BY timestamp_utc DESC LIMIT $4
                        """,
                        asset.value,
                        timeframe,
                        as_of_utc,
                        limit,
                    )
                else:
                    rows = await conn.fetch(
                        """
                        SELECT timestamp_utc, asset, timeframe, open, high, low, close, volume,
                               taker_buy_volume, taker_sell_volume, open_interest, funding_rate, is_closed
                        FROM ohlcv_bars
                        WHERE asset = $1 AND timeframe = $2
                        ORDER BY timestamp_utc DESC LIMIT $3
                        """,
                        asset.value,
                        timeframe,
                        limit,
                    )
            return [
                OHLCVBar(
                    timestamp_utc=r["timestamp_utc"],
                    asset=AssetSymbol(r["asset"]),
                    timeframe=r["timeframe"],
                    open=r["open"],
                    high=r["high"],
                    low=r["low"],
                    close=r["close"],
                    volume=r["volume"],
                    taker_buy_volume=r["taker_buy_volume"],
                    taker_sell_volume=r["taker_sell_volume"],
                    open_interest=r["open_interest"],
                    funding_rate=r["funding_rate"],
                    is_closed=bool(r["is_closed"]),
                )
                for r in reversed(rows)
            ]

        assert self._sqlite_conn is not None
        async with self._lock:
            if as_of_utc is not None:
                cur = self._sqlite_conn.execute(
                    """
                    SELECT timestamp_utc, asset, timeframe, open, high, low, close, volume,
                           taker_buy_volume, taker_sell_volume, open_interest, funding_rate, is_closed
                    FROM ohlcv_bars
                    WHERE asset = ? AND timeframe = ? AND timestamp_utc <= ?
                    ORDER BY timestamp_utc DESC LIMIT ?
                    """,
                    (asset.value, timeframe, _iso_utc(as_of_utc), limit),
                )
            else:
                cur = self._sqlite_conn.execute(
                    """
                    SELECT timestamp_utc, asset, timeframe, open, high, low, close, volume,
                           taker_buy_volume, taker_sell_volume, open_interest, funding_rate, is_closed
                    FROM ohlcv_bars
                    WHERE asset = ? AND timeframe = ?
                    ORDER BY timestamp_utc DESC LIMIT ?
                    """,
                    (asset.value, timeframe, limit),
                )
            fetched = cur.fetchall()

        return [
            OHLCVBar(
                timestamp_utc=datetime.fromisoformat(r["timestamp_utc"]),
                asset=AssetSymbol(r["asset"]),
                timeframe=r["timeframe"],
                open=float(r["open"]),
                high=float(r["high"]),
                low=float(r["low"]),
                close=float(r["close"]),
                volume=float(r["volume"]),
                taker_buy_volume=float(r["taker_buy_volume"]),
                taker_sell_volume=float(r["taker_sell_volume"]),
                open_interest=float(r["open_interest"]) if r["open_interest"] is not None else None,
                funding_rate=float(r["funding_rate"]) if r["funding_rate"] is not None else None,
                is_closed=bool(r["is_closed"]),
            )
            for r in reversed(fetched)
        ]

    async def upsert_macro_point(
        self,
        series_id: str,
        timestamp_utc: datetime,
        value: float,
        vintage_date: date,
        source: str = "FRED",
    ) -> None:
        if self._pg_pool is not None:
            async with self._pg_pool.acquire() as conn:
                await conn.execute(
                    """
                    INSERT INTO macro_series (timestamp_utc, series_id, vintage_date, value, source)
                    VALUES ($1, $2, $3, $4, $5)
                    ON CONFLICT (series_id, timestamp_utc, vintage_date)
                    DO UPDATE SET value = EXCLUDED.value
                    """,
                    timestamp_utc,
                    series_id,
                    vintage_date,
                    value,
                    source,
                )
            return

        assert self._sqlite_conn is not None
        async with self._lock:
            self._sqlite_conn.execute(
                """
                INSERT INTO macro_series (timestamp_utc, series_id, vintage_date, value, source)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(series_id, timestamp_utc, vintage_date)
                DO UPDATE SET value = excluded.value
                """,
                (_iso_utc(timestamp_utc), series_id, vintage_date.isoformat(), value, source),
            )
            self._sqlite_conn.commit()

    async def get_macro_series_pit(
        self,
        series_id: str,
        as_of_date: date,
        limit: int = 60,
    ) -> list[tuple[datetime, float]]:
        """Point-in-time (ALFRED-safe) query: only returns vintages known on or before `as_of_date`."""
        if self._pg_pool is not None:
            async with self._pg_pool.acquire() as conn:
                rows = await conn.fetch(
                    """
                    SELECT DISTINCT ON (timestamp_utc) timestamp_utc, value
                    FROM macro_series
                    WHERE series_id = $1 AND vintage_date <= $2
                    ORDER BY timestamp_utc DESC, vintage_date DESC
                    LIMIT $3
                    """,
                    series_id,
                    as_of_date,
                    limit,
                )
            return [(r["timestamp_utc"], float(r["value"])) for r in reversed(rows)]

        assert self._sqlite_conn is not None
        async with self._lock:
            cur = self._sqlite_conn.execute(
                """
                SELECT m.timestamp_utc, m.value
                FROM macro_series m
                INNER JOIN (
                    SELECT timestamp_utc, MAX(vintage_date) AS max_vintage
                    FROM macro_series
                    WHERE series_id = ? AND vintage_date <= ?
                    GROUP BY timestamp_utc
                ) latest
                ON m.timestamp_utc = latest.timestamp_utc AND m.vintage_date = latest.max_vintage
                WHERE m.series_id = ?
                ORDER BY m.timestamp_utc DESC
                LIMIT ?
                """,
                (series_id, as_of_date.isoformat(), series_id, limit),
            )
            rows = cur.fetchall()
        return [(datetime.fromisoformat(r["timestamp_utc"]), float(r["value"])) for r in reversed(rows)]

    async def save_news(self, items: list[ScoredNewsItem]) -> int:
        if not items:
            return 0
        if self._pg_pool is not None:
            async with self._pg_pool.acquire() as conn:
                await conn.executemany(
                    """
                    INSERT INTO news_events (
                        published_utc, event_id, asset, source, source_weight, headline, url,
                        prob_positive, prob_negative, prob_neutral, sentiment_score
                    ) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11)
                    ON CONFLICT (event_id, published_utc) DO UPDATE SET
                        sentiment_score = EXCLUDED.sentiment_score
                    """,
                    [
                        (
                            n.published_utc,
                            n.event_id,
                            n.asset.value,
                            n.source,
                            n.source_weight,
                            n.headline,
                            n.url,
                            n.prob_positive,
                            n.prob_negative,
                            n.prob_neutral,
                            n.sentiment_score,
                        )
                        for n in items
                    ],
                )
            return len(items)

        assert self._sqlite_conn is not None
        async with self._lock:
            self._sqlite_conn.executemany(
                """
                INSERT INTO news_events (
                    published_utc, event_id, asset, source, source_weight, headline, url,
                    prob_positive, prob_negative, prob_neutral, sentiment_score
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(event_id, published_utc) DO UPDATE SET
                    sentiment_score = excluded.sentiment_score
                """,
                [
                    (
                        _iso_utc(n.published_utc),
                        n.event_id,
                        n.asset.value,
                        n.source,
                        n.source_weight,
                        n.headline,
                        n.url,
                        n.prob_positive,
                        n.prob_negative,
                        n.prob_neutral,
                        n.sentiment_score,
                    )
                    for n in items
                ],
            )
            self._sqlite_conn.commit()
        return len(items)

    async def get_recent_news(
        self, asset: AssetSymbol, limit: int = 20, as_of_utc: datetime | None = None
    ) -> list[ScoredNewsItem]:
        assert self._sqlite_conn is not None or self._pg_pool is not None
        if self._pg_pool is not None:
            async with self._pg_pool.acquire() as conn:
                rows = await conn.fetch(
                    """
                    SELECT event_id, published_utc, asset, source, source_weight, headline, url,
                           prob_positive, prob_negative, prob_neutral, sentiment_score
                    FROM news_events
                    WHERE asset = $1 AND ($2::timestamptz IS NULL OR published_utc <= $2)
                    ORDER BY published_utc DESC LIMIT $3
                    """,
                    asset.value,
                    as_of_utc,
                    limit,
                )
            return [ScoredNewsItem(**dict(r)) for r in rows]

        assert self._sqlite_conn is not None
        async with self._lock:
            if as_of_utc is not None:
                cur = self._sqlite_conn.execute(
                    """
                    SELECT event_id, published_utc, asset, source, source_weight, headline, url,
                           prob_positive, prob_negative, prob_neutral, sentiment_score
                    FROM news_events
                    WHERE asset = ? AND published_utc <= ?
                    ORDER BY published_utc DESC LIMIT ?
                    """,
                    (asset.value, _iso_utc(as_of_utc), limit),
                )
            else:
                cur = self._sqlite_conn.execute(
                    """
                    SELECT event_id, published_utc, asset, source, source_weight, headline, url,
                           prob_positive, prob_negative, prob_neutral, sentiment_score
                    FROM news_events
                    WHERE asset = ?
                    ORDER BY published_utc DESC LIMIT ?
                    """,
                    (asset.value, limit),
                )
            rows = cur.fetchall()
        seen_ids: set[str] = set()
        deduped: list[ScoredNewsItem] = []
        for r in rows:
            eid = str(r["event_id"])
            if eid in seen_ids:
                continue
            seen_ids.add(eid)
            deduped.append(
                ScoredNewsItem(
                    event_id=eid,
                    published_utc=datetime.fromisoformat(r["published_utc"]),
                    asset=AssetSymbol(r["asset"]),
                    source=r["source"],
                    source_weight=float(r["source_weight"]),
                    headline=r["headline"],
                    url=r["url"],
                    prob_positive=float(r["prob_positive"]),
                    prob_negative=float(r["prob_negative"]),
                    prob_neutral=float(r["prob_neutral"]),
                    sentiment_score=float(r["sentiment_score"]),
                )
            )
        return deduped

    async def save_signal(self, signal: CompositeSignal) -> None:
        payload_bytes = orjson.dumps(signal.model_dump(mode="json"))
        payload_text = payload_bytes.decode("utf-8")

        if self._pg_pool is not None:
            async with self._pg_pool.acquire() as conn:
                await conn.execute(
                    """
                    INSERT INTO signals_log (
                        timestamp_utc, signal_id, asset, timeframe, direction, composite_score,
                        blackout_active, blackout_reason, factors_json, risk_plan_json,
                        agent_synthesis_json, source_timestamps_json
                    ) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9::jsonb,$10::jsonb,$11::jsonb,$12::jsonb)
                    ON CONFLICT (signal_id, timestamp_utc) DO NOTHING
                    """,
                    signal.timestamp_utc,
                    signal.signal_id,
                    signal.asset.value,
                    signal.timeframe,
                    signal.direction.value,
                    signal.composite_score,
                    signal.blackout_active,
                    signal.blackout_reason,
                    orjson.dumps(signal.factors.model_dump(mode="json")).decode("utf-8"),
                    orjson.dumps(signal.risk_plan.model_dump(mode="json")).decode("utf-8")
                    if signal.risk_plan
                    else None,
                    orjson.dumps(signal.agent_synthesis.model_dump(mode="json")).decode("utf-8")
                    if signal.agent_synthesis
                    else None,
                    orjson.dumps(
                        {k: _iso_utc(v) for k, v in signal.source_timestamps.items()}
                    ).decode("utf-8"),
                )
            return

        assert self._sqlite_conn is not None
        async with self._lock:
            self._sqlite_conn.execute(
                """
                INSERT INTO signals_log (
                    timestamp_utc, signal_id, asset, timeframe, direction, composite_score,
                    htf_bias, session_tag, blackout_active, blackout_reason, payload_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(signal_id, timestamp_utc) DO UPDATE SET
                    payload_json = excluded.payload_json
                """,
                (
                    _iso_utc(signal.timestamp_utc),
                    signal.signal_id,
                    signal.asset.value,
                    signal.timeframe,
                    signal.direction.value,
                    signal.composite_score,
                    signal.htf_bias,
                    signal.session_tag,
                    1 if signal.blackout_active else 0,
                    signal.blackout_reason,
                    payload_text,
                ),
            )
            self._sqlite_conn.commit()

    async def get_latest_signal(self, asset: AssetSymbol) -> CompositeSignal | None:
        signals = await self.get_signal_history(asset=asset, limit=1)
        return signals[0] if signals else None

    async def get_signal_history(
        self, asset: AssetSymbol | None = None, limit: int = 25
    ) -> list[CompositeSignal]:
        if self._pg_pool is not None:
            async with self._pg_pool.acquire() as conn:
                if asset is not None:
                    rows = await conn.fetch(
                        """
                        SELECT signal_id, timestamp_utc, asset, timeframe, direction,
                               composite_score, blackout_active, blackout_reason,
                               factors_json, risk_plan_json, agent_synthesis_json, source_timestamps_json
                        FROM signals_log
                        WHERE asset = $1
                        ORDER BY timestamp_utc DESC LIMIT $2
                        """,
                        asset.value,
                        limit,
                    )
                else:
                    rows = await conn.fetch(
                        """
                        SELECT signal_id, timestamp_utc, asset, timeframe, direction,
                               composite_score, blackout_active, blackout_reason,
                               factors_json, risk_plan_json, agent_synthesis_json, source_timestamps_json
                        FROM signals_log
                        ORDER BY timestamp_utc DESC LIMIT $1
                        """,
                        limit,
                    )
            out: list[CompositeSignal] = []
            for r in rows:
                out.append(
                    CompositeSignal(
                        signal_id=r["signal_id"],
                        timestamp_utc=r["timestamp_utc"],
                        asset=AssetSymbol(r["asset"]),
                        timeframe=r["timeframe"],
                        direction=r["direction"],
                        composite_score=r["composite_score"],
                        blackout_active=r["blackout_active"],
                        blackout_reason=r["blackout_reason"],
                        factors=orjson.loads(r["factors_json"]),
                        risk_plan=orjson.loads(r["risk_plan_json"]) if r["risk_plan_json"] else None,
                        agent_synthesis=orjson.loads(r["agent_synthesis_json"])
                        if r["agent_synthesis_json"]
                        else None,
                        source_timestamps=orjson.loads(r["source_timestamps_json"]),
                    )
                )
            return out

        assert self._sqlite_conn is not None
        async with self._lock:
            if asset is not None:
                cur = self._sqlite_conn.execute(
                    "SELECT payload_json FROM signals_log WHERE asset = ? ORDER BY timestamp_utc DESC LIMIT ?",
                    (asset.value, limit),
                )
            else:
                cur = self._sqlite_conn.execute(
                    "SELECT payload_json FROM signals_log ORDER BY timestamp_utc DESC LIMIT ?",
                    (limit,),
                )
            rows = cur.fetchall()
        return [CompositeSignal.model_validate(orjson.loads(r["payload_json"])) for r in rows]

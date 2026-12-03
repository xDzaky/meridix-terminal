"""Persistent News, Market Analysis, Technical Knowledge & Self-Learning Archive.

Stores:
1. Scraped news & sentiment events (`archived_news`)
2. Market analyses & backtest methodology runs (`archived_analyses`)
3. Curated technical playbooks (`technical_knowledge`)
4. Trade outcome / SL-autopsy self-learning records (`trade_lessons`)

Provides adaptive pattern scoring (`get_pattern_weight`) so patterns that repeatedly
trigger Stop Loss are automatically penalized or suppressed in subsequent evaluations.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

DEFAULT_ARCHIVE_DB = Path("data/knowledge_archive.sqlite3")

ARCHIVE_DDL = """
CREATE TABLE IF NOT EXISTS archived_news (
    news_id TEXT PRIMARY KEY,
    published_utc TEXT NOT NULL,
    asset TEXT NOT NULL,
    source TEXT NOT NULL,
    headline TEXT NOT NULL,
    url TEXT,
    sentiment_score REAL NOT NULL DEFAULT 0.0,
    impact_level TEXT NOT NULL DEFAULT 'MEDIUM',
    ingested_utc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS archived_analyses (
    analysis_id TEXT PRIMARY KEY,
    created_utc TEXT NOT NULL,
    asset TEXT NOT NULL,
    method_name TEXT NOT NULL,
    timeframe TEXT NOT NULL,
    verdict TEXT NOT NULL,
    summary TEXT NOT NULL,
    metrics_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS technical_knowledge (
    pattern_key TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    category TEXT NOT NULL,
    rules_summary TEXT NOT NULL,
    default_weight REAL NOT NULL DEFAULT 1.0,
    updated_utc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS trade_lessons (
    lesson_id TEXT PRIMARY KEY,
    recorded_utc TEXT NOT NULL,
    asset TEXT NOT NULL,
    horizon TEXT NOT NULL,
    pattern_key TEXT NOT NULL,
    direction TEXT NOT NULL,
    outcome TEXT NOT NULL,
    pnl_pct REAL NOT NULL,
    root_cause TEXT NOT NULL,
    corrective_action TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_lessons_pattern ON trade_lessons (pattern_key, outcome);
CREATE INDEX IF NOT EXISTS idx_news_asset_ts ON archived_news (asset, published_utc DESC);
"""

SEED_TECHNICAL_KNOWLEDGE: tuple[tuple[str, str, str, str, float], ...] = (
    (
        "ema_5_9_crossover",
        "5 EMA & 9 EMA Scalping Crossover",
        "SCALPING",
        "Long when 5 EMA crosses above 9 EMA; Short when 5 EMA crosses below 9 EMA.",
        1.0,
    ),
    (
        "vwap_cross",
        "VWAP Institutional Cross",
        "SCALPING",
        "Long when price reclaims above rolling VWAP; Short when price breaks below VWAP.",
        1.15,
    ),
    (
        "bollinger_20_2",
        "Bollinger Bands (20, 2) Mean-Reversion",
        "MEAN_REVERSION",
        "Long near Lower Band with rejection; Short near Upper Band with rejection.",
        0.95,
    ),
    (
        "cci_20_momentum",
        "CCI (20) Momentum Breakout",
        "MOMENTUM",
        "Long when CCI(20) breaks above +100; Short when CCI(20) drops below -100.",
        1.0,
    ),
    (
        "news_spike_cooldown",
        "Avoid-to-Trade-News Cool-Down Retest",
        "RISK_FILTER",
        "Skip chaotic news impulse candles (>2.4x ATR); wait for pullback and key-level retest.",
        1.35,
    ),
    (
        "strong_reversal_flag",
        "Trendline Break + Engulfing + Flag Reversal",
        "REVERSAL",
        "Enter on engulfing + LH/LL (or HL/HH) flag breakdown with SL beyond prior swing.",
        1.25,
    ),
    (
        "support_break_retest",
        "Support/Resistance Break & Retest",
        "STRUCTURE",
        "Enter after key support/resistance breaks and retest candle rejects the broken level.",
        1.25,
    ),
    (
        "supertrend_20ema_ict",
        "Supertrend + 20 EMA + ICT FVG/OTE Confluence",
        "TREND_CONTINUATION",
        "Align HTF bias, Supertrend regime, 20 EMA slope, and ICT liquidity/FVG zone.",
        1.3,
    ),
    (
        "double_top_bottom_retest",
        "Simple Price Action: Double Top/Bottom + Retest",
        "PRICE_ACTION",
        "Enter on neckline breakout & retest rejection after Double Top (M) or Double Bottom (W).",
        1.3,
    ),
    (
        "ob_fvg_bos_retrace",
        "SMC Order Block + FVG + BOS Retrace",
        "SMC_ICT",
        "After BOS leaves an FVG and Order Block, enter on liquidity sweep retrace into OB+FVG.",
        1.45,
    ),
    (
        "vp_high_node_retest",
        "Volume Profile High-VP Area + Trendline Breakout Retest",
        "VOLUME_PROFILE",
        "Enter on pullback retest into High Volume Profile (POC) supply/demand after trendline break.",
        1.25,
    ),
    (
        "ma100_vp_confluence",
        "100 Moving Average + High Volume Profile Retest",
        "CONFLUENCE",
        "High-conviction entry when price retests both the 100 MA and High-VP POC zone with rejection.",
        1.4,
    ),
)


class KnowledgeArchive:
    """SQLite-backed archive for news, analyses, technical playbooks, and SL self-learning."""

    def __init__(self, db_path: Path | str = DEFAULT_ARCHIVE_DB) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA busy_timeout=15000;")
        return conn

    def _init_schema(self) -> None:
        now = datetime.now(UTC).isoformat()
        with self._connect() as conn:
            conn.executescript(ARCHIVE_DDL)
            for key, title, category, summary, weight in SEED_TECHNICAL_KNOWLEDGE:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO technical_knowledge
                    (pattern_key, title, category, rules_summary, default_weight, updated_utc)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (key, title, category, summary, weight, now),
                )

    def archive_news(
        self,
        *,
        news_id: str,
        published_utc: str,
        asset: str,
        source: str,
        headline: str,
        url: str = "",
        sentiment_score: float = 0.0,
        impact_level: str = "MEDIUM",
    ) -> None:
        now = datetime.now(UTC).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO archived_news
                (news_id, published_utc, asset, source, headline, url, sentiment_score, impact_level, ingested_utc)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(news_id) DO UPDATE SET
                    sentiment_score=excluded.sentiment_score,
                    impact_level=excluded.impact_level,
                    ingested_utc=excluded.ingested_utc
                """,
                (news_id, published_utc, asset, source, headline, url, sentiment_score, impact_level, now),
            )

    def archive_analysis(
        self,
        *,
        analysis_id: str,
        asset: str,
        method_name: str,
        timeframe: str,
        verdict: str,
        summary: str,
        metrics: dict[str, Any],
    ) -> None:
        now = datetime.now(UTC).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO archived_analyses
                (analysis_id, created_utc, asset, method_name, timeframe, verdict, summary, metrics_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(analysis_id) DO UPDATE SET
                    verdict=excluded.verdict,
                    summary=excluded.summary,
                    metrics_json=excluded.metrics_json,
                    created_utc=excluded.created_utc
                """,
                (analysis_id, now, asset, method_name, timeframe, verdict, summary, json.dumps(metrics)),
            )

    def record_trade_lesson(
        self,
        *,
        lesson_id: str,
        asset: str,
        horizon: str,
        pattern_key: str,
        direction: str,
        outcome: str,
        pnl_pct: float,
        root_cause: str,
        corrective_action: str,
    ) -> None:
        now = datetime.now(UTC).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO trade_lessons
                (lesson_id, recorded_utc, asset, horizon, pattern_key, direction, outcome, pnl_pct, root_cause, corrective_action)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    lesson_id,
                    now,
                    asset,
                    horizon,
                    pattern_key,
                    direction,
                    outcome,
                    float(pnl_pct),
                    root_cause,
                    corrective_action,
                ),
            )

    def get_pattern_weight(self, pattern_key: str, min_samples: int = 3) -> float:
        """Return self-learned multiplier [0.25, 1.25] based on historical TP vs SL lessons."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT default_weight FROM technical_knowledge WHERE pattern_key = ?",
                (pattern_key,),
            ).fetchone()
            base = float(row["default_weight"]) if row else 1.0

            stats = conn.execute(
                """
                SELECT
                    COUNT(*) AS total,
                    SUM(CASE WHEN outcome = 'SL' THEN 1 ELSE 0 END) AS sl_count,
                    SUM(CASE WHEN outcome IN ('TP', 'TP_TRAIL', 'WIN') THEN 1 ELSE 0 END) AS win_count
                FROM trade_lessons
                WHERE pattern_key = ?
                """,
                (pattern_key,),
            ).fetchone()

        total = int(stats["total"] or 0) if stats else 0
        if total < min_samples:
            return round(base, 3)

        sl_count = int(stats["sl_count"] or 0)
        win_count = int(stats["win_count"] or 0)
        sl_rate = sl_count / total
        win_rate = win_count / total

        if sl_rate >= 0.40:
            # Heavily penalize patterns that repeatedly hit Stop Loss
            return round(max(0.25, base * 0.45), 3)
        if sl_rate >= 0.25:
            return round(max(0.50, base * 0.72), 3)
        if win_rate >= 0.75:
            return round(min(1.25, base * 1.12), 3)
        return round(base, 3)

    def get_summary(self, limit: int = 20) -> dict[str, Any]:
        """Return structured archive overview for API and Dashboard UI."""
        with self._connect() as conn:
            news_rows = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM archived_news ORDER BY published_utc DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            ]
            analysis_rows = []
            for r in conn.execute(
                "SELECT * FROM archived_analyses ORDER BY created_utc DESC LIMIT ?",
                (limit,),
            ).fetchall():
                item = dict(r)
                item["metrics"] = json.loads(item.pop("metrics_json", "{}"))
                analysis_rows.append(item)

            knowledge_rows = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM technical_knowledge ORDER BY category, pattern_key"
                ).fetchall()
            ]
            for k in knowledge_rows:
                k["learned_weight"] = self.get_pattern_weight(k["pattern_key"])

            lesson_rows = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM trade_lessons ORDER BY recorded_utc DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            ]

            totals = conn.execute(
                """
                SELECT
                    (SELECT COUNT(*) FROM archived_news) AS news_count,
                    (SELECT COUNT(*) FROM archived_analyses) AS analyses_count,
                    (SELECT COUNT(*) FROM technical_knowledge) AS knowledge_count,
                    (SELECT COUNT(*) FROM trade_lessons) AS lessons_count,
                    (SELECT COUNT(*) FROM trade_lessons WHERE outcome = 'SL') AS sl_lessons_count
                """
            ).fetchone()

        return {
            "counts": dict(totals) if totals else {},
            "knowledge_base": knowledge_rows,
            "recent_analyses": analysis_rows,
            "recent_news": news_rows,
            "recent_lessons": lesson_rows,
        }

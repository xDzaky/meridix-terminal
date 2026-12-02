"""Persistent Trade State Machine, Order Ledger & Parity Audit Log (`src/live/state_store.py`).

Implements PRD v4 Section 4.3 & 4.4:
- Tables: `live_positions`, `order_ledger` (idempotent `client_order_id`), `parity_log`
- Survives `SIGKILL` crashes and allows deterministic startup reconciliation + 100% replay parity audits.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

STATE_DDL = """
CREATE TABLE IF NOT EXISTS live_positions (
    position_id TEXT PRIMARY KEY,
    asset TEXT NOT NULL,
    side TEXT NOT NULL,
    setup_name TEXT NOT NULL,
    state TEXT NOT NULL,
    entry_price REAL NOT NULL,
    initial_sl REAL NOT NULL,
    current_sl REAL NOT NULL,
    bep_price REAL NOT NULL,
    tp1_price REAL NOT NULL,
    tp2_price REAL NOT NULL,
    initial_qty REAL NOT NULL,
    remaining_qty REAL NOT NULL,
    risk_dist REAL NOT NULL,
    sl_order_id TEXT,
    tp1_order_id TEXT,
    tp2_order_id TEXT,
    realized_pnl_usd REAL NOT NULL DEFAULT 0.0,
    fees_usd REAL NOT NULL DEFAULT 0.0,
    trailing_mode TEXT NOT NULL DEFAULT 'SUPERTREND',
    exit_reason TEXT,
    opened_utc TEXT NOT NULL,
    updated_utc TEXT NOT NULL,
    closed_utc TEXT
);

CREATE TABLE IF NOT EXISTS order_ledger (
    client_order_id TEXT PRIMARY KEY,
    broker_order_id TEXT NOT NULL,
    position_id TEXT NOT NULL,
    asset TEXT NOT NULL,
    kind TEXT NOT NULL,
    price REAL NOT NULL,
    qty REAL NOT NULL,
    status TEXT NOT NULL,
    created_utc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS parity_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp_utc TEXT NOT NULL,
    asset TEXT NOT NULL,
    bar_json TEXT NOT NULL,
    macro_score REAL NOT NULL,
    signal_action TEXT NOT NULL,
    setup_name TEXT NOT NULL,
    score REAL NOT NULL,
    position_state TEXT NOT NULL,
    event_note TEXT
);
"""


@dataclass
class LivePositionRecord:
    position_id: str
    asset: str
    side: Literal["LONG", "SHORT"]
    setup_name: str
    state: Literal["OPEN_INITIAL", "BEP_ARMED", "TP2_FILLED", "RUNNER_TRAILING", "CLOSED"]
    entry_price: float
    initial_sl: float
    current_sl: float
    bep_price: float
    tp1_price: float
    tp2_price: float
    initial_qty: float
    remaining_qty: float
    risk_dist: float
    sl_order_id: str | None = None
    tp1_order_id: str | None = None
    tp2_order_id: str | None = None
    realized_pnl_usd: float = 0.0
    fees_usd: float = 0.0
    trailing_mode: Literal["SUPERTREND", "CHANDELIER"] = "SUPERTREND"
    exit_reason: str | None = None
    opened_utc: str = ""
    updated_utc: str = ""
    closed_utc: str | None = None


class LiveStateStore:
    """SQLite persistent store for crash-proof 24/7 position & parity management."""

    def __init__(self, db_path: str | Path = ":memory:") -> None:
        self.db_path = str(db_path)
        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(STATE_DDL)
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def save_position(self, pos: LivePositionRecord) -> None:
        now = datetime.now(UTC).isoformat()
        opened = pos.opened_utc or now
        self._conn.execute(
            """
            INSERT INTO live_positions (
                position_id, asset, side, setup_name, state, entry_price, initial_sl, current_sl,
                bep_price, tp1_price, tp2_price, initial_qty, remaining_qty, risk_dist,
                sl_order_id, tp1_order_id, tp2_order_id, realized_pnl_usd, fees_usd,
                trailing_mode, exit_reason, opened_utc, updated_utc, closed_utc
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(position_id) DO UPDATE SET
                state=excluded.state,
                current_sl=excluded.current_sl,
                remaining_qty=excluded.remaining_qty,
                sl_order_id=excluded.sl_order_id,
                tp1_order_id=excluded.tp1_order_id,
                tp2_order_id=excluded.tp2_order_id,
                realized_pnl_usd=excluded.realized_pnl_usd,
                fees_usd=excluded.fees_usd,
                exit_reason=excluded.exit_reason,
                updated_utc=excluded.updated_utc,
                closed_utc=excluded.closed_utc
            """,
            (
                pos.position_id,
                pos.asset,
                pos.side,
                pos.setup_name,
                pos.state,
                pos.entry_price,
                pos.initial_sl,
                pos.current_sl,
                pos.bep_price,
                pos.tp1_price,
                pos.tp2_price,
                pos.initial_qty,
                pos.remaining_qty,
                pos.risk_dist,
                pos.sl_order_id,
                pos.tp1_order_id,
                pos.tp2_order_id,
                pos.realized_pnl_usd,
                pos.fees_usd,
                pos.trailing_mode,
                pos.exit_reason,
                opened,
                now,
                pos.closed_utc,
            ),
        )
        self._conn.commit()

    def get_open_position(self, asset: str) -> LivePositionRecord | None:
        row = self._conn.execute(
            "SELECT * FROM live_positions WHERE asset = ? AND state != 'CLOSED' ORDER BY opened_utc DESC LIMIT 1",
            (asset,),
        ).fetchone()
        return self._row_to_pos(row) if row else None

    def get_all_positions(self, asset: str | None = None) -> list[LivePositionRecord]:
        if asset:
            rows = self._conn.execute(
                "SELECT * FROM live_positions WHERE asset = ? ORDER BY opened_utc ASC",
                (asset,),
            ).fetchall()
        else:
            rows = self._conn.execute("SELECT * FROM live_positions ORDER BY opened_utc ASC").fetchall()
        return [self._row_to_pos(r) for r in rows]

    @staticmethod
    def _row_to_pos(r: sqlite3.Row) -> LivePositionRecord:
        return LivePositionRecord(
            position_id=r["position_id"],
            asset=r["asset"],
            side=r["side"],
            setup_name=r["setup_name"],
            state=r["state"],
            entry_price=float(r["entry_price"]),
            initial_sl=float(r["initial_sl"]),
            current_sl=float(r["current_sl"]),
            bep_price=float(r["bep_price"]),
            tp1_price=float(r["tp1_price"]),
            tp2_price=float(r["tp2_price"]),
            initial_qty=float(r["initial_qty"]),
            remaining_qty=float(r["remaining_qty"]),
            risk_dist=float(r["risk_dist"]),
            sl_order_id=r["sl_order_id"],
            tp1_order_id=r["tp1_order_id"],
            tp2_order_id=r["tp2_order_id"],
            realized_pnl_usd=float(r["realized_pnl_usd"]),
            fees_usd=float(r["fees_usd"]),
            trailing_mode=r["trailing_mode"],
            exit_reason=r["exit_reason"],
            opened_utc=r["opened_utc"],
            updated_utc=r["updated_utc"],
            closed_utc=r["closed_utc"],
        )

    def has_client_order(self, client_order_id: str) -> str | None:
        row = self._conn.execute(
            "SELECT broker_order_id FROM order_ledger WHERE client_order_id = ?",
            (client_order_id,),
        ).fetchone()
        return str(row["broker_order_id"]) if row else None

    def record_order(
        self,
        client_order_id: str,
        broker_order_id: str,
        position_id: str,
        asset: str,
        kind: str,
        price: float,
        qty: float,
        status: str = "OPEN",
    ) -> None:
        self._conn.execute(
            """
            INSERT INTO order_ledger (
                client_order_id, broker_order_id, position_id, asset, kind, price, qty, status, created_utc
            ) VALUES (?,?,?,?,?,?,?,?,?)
            ON CONFLICT(client_order_id) DO UPDATE SET status=excluded.status
            """,
            (
                client_order_id,
                broker_order_id,
                position_id,
                asset,
                kind,
                price,
                qty,
                status,
                datetime.now(UTC).isoformat(),
            ),
        )
        self._conn.commit()

    def count_orders_for_position(self, position_id: str) -> int:
        row = self._conn.execute(
            "SELECT COUNT(*) AS cnt FROM order_ledger WHERE position_id = ?",
            (position_id,),
        ).fetchone()
        return int(row["cnt"]) if row else 0

    def append_parity_log(
        self,
        timestamp_utc: datetime,
        asset: str,
        bar_dict: dict[str, Any],
        macro_score: float,
        signal_action: str,
        setup_name: str,
        score: float,
        position_state: str,
        event_note: str | None = None,
    ) -> None:
        self._conn.execute(
            """
            INSERT INTO parity_log (
                timestamp_utc, asset, bar_json, macro_score, signal_action, setup_name, score, position_state, event_note
            ) VALUES (?,?,?,?,?,?,?,?,?)
            """,
            (
                timestamp_utc.isoformat(),
                asset,
                json.dumps(bar_dict, default=str),
                float(macro_score),
                signal_action,
                setup_name,
                float(score),
                position_state,
                event_note,
            ),
        )
        self._conn.commit()

    def read_parity_log(self, asset: str | None = None) -> list[dict[str, Any]]:
        if asset:
            rows = self._conn.execute(
                "SELECT * FROM parity_log WHERE asset = ? ORDER BY id ASC",
                (asset,),
            ).fetchall()
        else:
            rows = self._conn.execute("SELECT * FROM parity_log ORDER BY id ASC").fetchall()
        return [dict(r) for r in rows]

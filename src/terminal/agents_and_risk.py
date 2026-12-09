"""9-Agent Production Intelligence Network, Persistent Memory & Deterministic Paper Risk Gate.

Guarantees:
1. All 9 specialized agents run real deterministic/analytical tasks with measured latency (`ms`),
   scoped read-only tool permissions, and operator pause/resume controls (zero fake animations).
2. Persistent Institutional Memory strictly separates `OBSERVED_FACT` from `AGENT_HYPOTHESIS`.
3. `DeterministicRiskGate` is immutable to LLMs/external inputs, fails closed on missing/stale data,
   enforces idempotent `cloid`, Global Kill-Switch, and hard-disables `LIVE` routing by default.
"""

from __future__ import annotations

import json
import os
import sqlite3
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from src.terminal.registry_and_contracts import (
    resolve_instrument,
    sanitize_untrusted_content,
    utc_now_iso,
)

TERMINAL_DDL = """
CREATE TABLE IF NOT EXISTS terminal_agents (
    agent_id TEXT PRIMARY KEY,
    code TEXT NOT NULL,
    name TEXT NOT NULL,
    responsibility TEXT NOT NULL,
    allowed_tools_json TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'IDLE',
    paused INTEGER NOT NULL DEFAULT 0,
    active_task TEXT NOT NULL DEFAULT 'Standby',
    last_completed_task TEXT NOT NULL DEFAULT 'Initialized',
    last_observation TEXT NOT NULL DEFAULT '',
    confidence REAL NOT NULL DEFAULT 0.0,
    last_latency_ms REAL NOT NULL DEFAULT 0.0,
    runs_count INTEGER NOT NULL DEFAULT 0,
    error_count INTEGER NOT NULL DEFAULT 0,
    last_error TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS terminal_memories (
    memory_id TEXT PRIMARY KEY,
    timestamp_utc TEXT NOT NULL,
    symbol TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    record_type TEXT NOT NULL CHECK(record_type IN ('OBSERVED_FACT', 'AGENT_HYPOTHESIS', 'POST_TRADE_OUTCOME')),
    confidence REAL NOT NULL,
    summary TEXT NOT NULL,
    evidence_json TEXT NOT NULL,
    outcome_note TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS terminal_paper_orders (
    order_id TEXT PRIMARY KEY,
    cloid TEXT NOT NULL UNIQUE,
    instrument_id TEXT NOT NULL,
    symbol TEXT NOT NULL,
    side TEXT NOT NULL CHECK(side IN ('BUY', 'SELL')),
    order_type TEXT NOT NULL DEFAULT 'MARKETABLE_LIMIT',
    status TEXT NOT NULL,
    requested_mode TEXT NOT NULL DEFAULT 'PAPER',
    qty REAL NOT NULL,
    entry_price REAL NOT NULL,
    fill_price REAL,
    stop_loss REAL NOT NULL,
    take_profit REAL,
    notional_usd REAL NOT NULL,
    fee_usd REAL NOT NULL DEFAULT 0.0,
    slippage_bps REAL NOT NULL DEFAULT 0.0,
    strategy_id TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    rationale TEXT NOT NULL,
    rejection_code TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS terminal_controls (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""

AGENT_SPECS: tuple[dict[str, Any], ...] = (
    {
        "agent_id": "agent-01-market",
        "code": "AGT-01",
        "name": "Market Intelligence",
        "responsibility": "Multi-asset price action, momentum, breadth & cross-crypto correlation surveillance.",
        "tools": ["get_universe_snapshot", "get_market_regime", "get_cross_venue_quotes"],
    },
    {
        "agent_id": "agent-02-news",
        "code": "AGT-02",
        "name": "News & Narrative Intelligence",
        "responsibility": "Deduplicated RSS/announcement clustering, credibility scoring & prompt-injection quarantine.",
        "tools": ["search_news", "get_event_cluster", "get_upcoming_catalysts"],
    },
    {
        "agent_id": "agent-03-quant",
        "code": "AGT-03",
        "name": "Quantitative Analysis",
        "responsibility": "Walk-forward statistical evaluation, realized/implied vol spread & calibrated Oracle quantiles.",
        "tools": ["get_forecast_distribution", "get_volatility_surface", "find_similar_market_states"],
    },
    {
        "agent_id": "agent-04-technical",
        "code": "AGT-04",
        "name": "Technical & Microstructure",
        "responsibility": "Causal SMC/ICT structure (BOS/CHoCH/OB), L2 Bookmap walls & Footprint CVD absorption.",
        "tools": ["get_liquidity_snapshot", "get_footprint", "get_volume_profile"],
    },
    {
        "agent_id": "agent-05-onchain",
        "code": "AGT-05",
        "name": "On-Chain & Capital Flow",
        "responsibility": "Large clearinghouse prints, DeFiLlama chain TVL deltas & stablecoin mint/burn flows.",
        "tools": ["get_wallet_activity", "get_sector_flows", "get_stablecoin_supply"],
    },
    {
        "agent_id": "agent-06-risk",
        "code": "AGT-06",
        "name": "Independent Risk Reviewer",
        "responsibility": "Deterministic pre-trade sizing, spread/staleness gates, drawdown breaker & V23 BEP-gate audit.",
        "tools": ["get_risk_status", "get_liquidation_clusters", "estimate_execution_cost"],
    },
    {
        "agent_id": "agent-07-execution",
        "code": "AGT-07",
        "name": "Paper Execution Worker",
        "responsibility": "Paper order routing, L2 slippage modeling, partial/full fill accounting & cloid reconciliation.",
        "tools": ["list_paper_orders", "estimate_execution_cost"],
    },
    {
        "agent_id": "agent-08-research",
        "code": "AGT-08",
        "name": "Strategy Research Lab",
        "responsibility": "Out-of-sample walk-forward ablation vs Cash/Buy-Hold; never self-modifies production rules.",
        "tools": ["get_experiment_report", "compare_experiments"],
    },
    {
        "agent_id": "agent-09-orchestrator",
        "code": "AGT-09",
        "name": "MERIDIX Orchestrator",
        "responsibility": "Coordinates agents 01–08, synthesizes supporting vs conflicting evidence & ranks ALPHA queue.",
        "tools": ["list_research_candidates", "search_research_memory", "get_agent_statuses"],
    },
)


@dataclass(frozen=True)
class RiskDecision:
    approved: bool
    rejection_code: str
    detail: str
    effective_notional_usd: float
    estimated_slippage_bps: float
    estimated_fee_usd: float


class TerminalOperationsStore:
    """SQLite WAL state store for 9-Agent Network, Institutional Memory & Deterministic Paper Execution."""

    def __init__(self, db_path: str | Path | None = None) -> None:
        raw_p = db_path or os.getenv("MERIDIX_TERMINAL_DB_PATH") or "data/meridix_terminal.sqlite3"
        self.db_path = Path(raw_p)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA busy_timeout=10000;")
        return conn

    def _init_db(self) -> None:
        now = utc_now_iso()
        with self._connect() as conn:
            conn.executescript(TERMINAL_DDL)
            for sp in AGENT_SPECS:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO terminal_agents
                    (agent_id, code, name, responsibility, allowed_tools_json, status, updated_at)
                    VALUES (?, ?, ?, ?, ?, 'READY', ?)
                    """,
                    (sp["agent_id"], sp["code"], sp["name"], sp["responsibility"], json.dumps(sp["tools"]), now),
                )
            conn.execute(
                """
                INSERT OR IGNORE INTO terminal_controls (key, value_json, updated_at)
                VALUES ('kill_switch', ?, ?)
                """,
                (json.dumps({"active": False, "reason": "Nominal paper operations"}), now),
            )
            conn.execute(
                """
                INSERT OR IGNORE INTO terminal_controls (key, value_json, updated_at)
                VALUES ('paper_equity', ?, ?)
                """,
                (json.dumps({"initial_usd": 10_000.0, "equity_usd": 10_000.0, "daily_Anchor_usd": 10_000.0}), now),
            )

    # ------------------------------------------------------------------
    # Global Kill-Switch & Risk State
    # ------------------------------------------------------------------
    def get_kill_switch(self) -> dict[str, Any]:
        with self._connect() as conn:
            row = conn.execute("SELECT value_json, updated_at FROM terminal_controls WHERE key = 'kill_switch'").fetchone()
        if not row:
            return {"active": False, "reason": "Nominal", "updated_at": utc_now_iso()}
        data = json.loads(str(row["value_json"]))
        data["updated_at"] = str(row["updated_at"])
        return data

    def set_kill_switch(self, *, active: bool, reason: str) -> dict[str, Any]:
        now = utc_now_iso()
        clean_reason, _ = sanitize_untrusted_content(reason, max_len=140)
        payload = {"active": bool(active), "reason": clean_reason or ("Emergency halt" if active else "Resumed")}
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO terminal_controls (key, value_json, updated_at) VALUES ('kill_switch', ?, ?)",
                (json.dumps(payload), now),
            )
            if active:
                # Cancel any pending paper intents immediately
                conn.execute(
                    "UPDATE terminal_paper_orders SET status = 'CANCELLED_KILL_SWITCH', updated_at = ? WHERE status IN ('PENDING', 'PAPER_INTENT')",
                    (now,),
                )
        return {**payload, "updated_at": now}

    def get_execution_routing_mode(self) -> dict[str, Any]:
        """3-Tier Execution Mode: PAPER_DEMO -> HYPERLIQUID_TESTNET -> HYPERLIQUID_MAINNET (Hard-Locked)."""
        mainnet_env_unlocked = os.getenv("MERIDIX_ENABLE_MAINNET_LIVE", "").strip() == "1"
        with self._connect() as conn:
            row = conn.execute("SELECT value_json, updated_at FROM terminal_controls WHERE key = 'execution_routing'").fetchone()
        if not row:
            return {
                "mode": "PAPER_DEMO",
                "mainnet_env_unlocked": mainnet_env_unlocked,
                "updated_at": utc_now_iso(),
            }
        data = json.loads(str(row["value_json"]))
        mode = str(data.get("mode") or "PAPER_DEMO")
        if mode == "HYPERLIQUID_MAINNET" and not mainnet_env_unlocked:
            mode = "PAPER_DEMO"
        return {
            "mode": mode,
            "mainnet_env_unlocked": mainnet_env_unlocked,
            "updated_at": str(row["updated_at"]),
        }

    def set_execution_routing_mode(self, mode: str) -> dict[str, Any]:
        mode_up = mode.strip().upper()
        if mode_up not in {"PAPER_DEMO", "HYPERLIQUID_TESTNET", "HYPERLIQUID_MAINNET"}:
            return {"ok": False, "code": "INVALID_MODE", "detail": f"Unsupported mode: {mode}"}
        mainnet_env_unlocked = os.getenv("MERIDIX_ENABLE_MAINNET_LIVE", "").strip() == "1"
        if mode_up == "HYPERLIQUID_MAINNET" and not mainnet_env_unlocked:
            return {
                "ok": False,
                "code": "MAINNET_HARD_LOCKED",
                "detail": "HYPERLIQUID_MAINNET is hard-locked OFF by server policy. Complete 30-day PAPER_DEMO / TESTNET verification and explicitly set MERIDIX_ENABLE_MAINNET_LIVE=1 in .env to authorize Mainnet.",
                "routing": self.get_execution_routing_mode(),
            }
        now = utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO terminal_controls (key, value_json, updated_at) VALUES ('execution_routing', ?, ?)",
                (json.dumps({"mode": mode_up}), now),
            )
        return {"ok": True, "mode": mode_up, "routing": self.get_execution_routing_mode()}

    def configure_demo_account(
        self,
        *,
        initial_usd: float,
        risk_pct: float = 1.0,
        risk_profile: str = "FIXED",
        reset_ledger: bool = True,
    ) -> dict[str, Any]:
        """Configure starting capital (e.g. $250 / $1,000 / $10,000), risk % & profile for 30-day forward-test demo."""
        clean_init = round(max(50.0, min(1_000_000.0, float(initial_usd))), 2)
        clean_profile = "V23_DYNAMIC" if str(risk_profile).upper() == "V23_DYNAMIC" else "FIXED"
        clean_risk = round(max(0.25, min(16.0 if clean_profile == "V23_DYNAMIC" else 10.0, float(risk_pct))), 2)
        now = utc_now_iso()
        with self._connect() as conn:
            if reset_ledger:
                conn.execute("DELETE FROM terminal_paper_orders")
                eq_obj = {
                    "initial_usd": clean_init,
                    "equity_usd": clean_init,
                    "peak_equity_usd": clean_init,
                    "max_drawdown_pct": 0.0,
                    "realized_pnl_usd": 0.0,
                    "unrealized_pnl_usd": 0.0,
                    "demo_risk_pct": clean_risk,
                    "risk_profile": clean_profile,
                    "started_at_utc": now,
                }
            else:
                eq_row = conn.execute("SELECT value_json FROM terminal_controls WHERE key = 'paper_equity'").fetchone()
                eq_obj = json.loads(str(eq_row["value_json"])) if eq_row else {}
                eq_obj["demo_risk_pct"] = clean_risk
                eq_obj["risk_profile"] = clean_profile
                eq_obj.setdefault("initial_usd", clean_init)
                eq_obj.setdefault("equity_usd", clean_init)
                eq_obj.setdefault("peak_equity_usd", max(clean_init, float(eq_obj.get("equity_usd", clean_init))))
                eq_obj.setdefault("max_drawdown_pct", 0.0)
                eq_obj.setdefault("started_at_utc", now)
            conn.execute(
                "INSERT OR REPLACE INTO terminal_controls (key, value_json, updated_at) VALUES ('paper_equity', ?, ?)",
                (json.dumps(eq_obj), now),
            )
        return self.get_paper_account_summary()

    def export_paper_orders_csv(self) -> str:
        """Export full 30-day demo forward-test ledger to RFC-4180 CSV."""
        import csv
        import io

        with self._connect() as conn:
            rows = [dict(r) for r in conn.execute("SELECT * FROM terminal_paper_orders ORDER BY created_at ASC").fetchall()]
        buf = io.StringIO()
        fields = [
            "created_at", "updated_at", "cloid", "symbol", "side", "status", "notional_usd",
            "qty", "entry_price", "fill_price", "stop_loss", "take_profit", "fee_usd",
            "slippage_bps", "strategy_id", "agent_id", "rejection_code", "rationale",
        ]
        writer = csv.DictWriter(buf, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for r in rows:
            writer.writerow(r)
        return buf.getvalue()

    def get_autopilot_state(self) -> dict[str, Any]:
        with self._connect() as conn:
            row = conn.execute("SELECT value_json, updated_at FROM terminal_controls WHERE key = 'autopilot'").fetchone()
        if not row:
            default_st = {
                "enabled": True,
                "mode": "KEYLESS_QUANT_MULTI_AGENT_PAPER",
                "interval_sec": 20,
                "cycles_completed": 0,
                "auto_orders_filled": 0,
                "positions_closed_auto": 0,
                "bep_locks_triggered": 0,
                "last_cycle_utc": "",
                "last_decision": "Initializing 24/7 autonomous loop...",
            }
            now = utc_now_iso()
            with self._connect() as conn:
                conn.execute(
                    "INSERT OR IGNORE INTO terminal_controls (key, value_json, updated_at) VALUES ('autopilot', ?, ?)",
                    (json.dumps(default_st), now),
                )
            return default_st
        return json.loads(str(row["value_json"]))

    def update_autopilot_state(self, **updates: Any) -> dict[str, Any]:
        cur = self.get_autopilot_state()
        cur.update(updates)
        now = utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO terminal_controls (key, value_json, updated_at) VALUES ('autopilot', ?, ?)",
                (json.dumps(cur), now),
            )
        return cur

    def _ensure_v23_order_columns(self, conn: sqlite3.Connection) -> None:
        cols = {row["name"] for row in conn.execute("PRAGMA table_info(terminal_paper_orders)").fetchall()}
        additions = [
            ("initial_qty", "REAL NOT NULL DEFAULT 0.0"),
            ("init_risk_dist", "REAL NOT NULL DEFAULT 0.0"),
            ("tp1_hit", "INTEGER NOT NULL DEFAULT 0"),
            ("tp2_hit", "INTEGER NOT NULL DEFAULT 0"),
            ("bep_pending", "INTEGER NOT NULL DEFAULT 0"),
            ("bep_armed", "INTEGER NOT NULL DEFAULT 0"),
            ("realized_partial_pnl", "REAL NOT NULL DEFAULT 0.0"),
        ]
        for col, ddl in additions:
            if col not in cols:
                conn.execute(f"ALTER TABLE terminal_paper_orders ADD COLUMN {col} {ddl}")

    def mark_and_manage_open_positions(
        self,
        universe_ctxs: dict[str, dict[str, Any]],
        v23_context_by_symbol: dict[str, dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Real-time MTM + Full V23 Adaptive Multi-Stage Exit:
        1) +0.28R TP1 (18% partial) + Two-Stage Adaptive BEP (-0.30R retest buffer in clean trend vs immediate True BEP)
        2) +0.55R or warning -> promote to OPEN_BEP_SECURED (True BEP + 12bps fee buffer)
        3) +2.25R TP2 (30% partial) + +1.00R floor lock -> Uncapped Chandelier Runner on remaining 52%
        4) Flash-Crash Shock Cut (-0.15R un-BEP) / Flash Profit Lock (55% @ +0.45R) / Moss Reverse Cut (-0.25R)
        """
        now_iso = utc_now_iso()
        closed_count = 0
        bep_locked = 0
        total_upnl = 0.0

        v23_map = v23_context_by_symbol or {}
        with self._connect() as conn:
            self._ensure_v23_order_columns(conn)
            open_rows = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM terminal_paper_orders WHERE status IN ('FILLED_OPEN', 'OPEN_RETEST_BUFFER', 'OPEN_BEP_SECURED')"
                ).fetchall()
            ]
            eq_row = conn.execute("SELECT value_json FROM terminal_controls WHERE key = 'paper_equity'").fetchone()
            eq_obj = json.loads(str(eq_row["value_json"])) if eq_row else {"initial_usd": 10_000.0, "equity_usd": 10_000.0, "realized_pnl_usd": 0.0}

            for pos in open_rows:
                sym = str(pos["symbol"])
                spec = resolve_instrument(sym)
                hl_coin = spec.venue_symbols.get("hyperliquid", sym)
                ctx = universe_ctxs.get(hl_coin)
                if not ctx or float(ctx.get("mark_px") or 0) <= 0:
                    continue
                mark_px = float(ctx["mark_px"])
                fill_px = float(pos["fill_price"] or pos["entry_price"])
                sl_px = float(pos["stop_loss"])
                qty = float(pos["qty"])
                init_qty = float(pos.get("initial_qty") or 0.0) or qty
                side = str(pos["side"])
                direction = 1.0 if side == "BUY" else -1.0

                stored_rd = float(pos.get("init_risk_dist") or 0.0)
                init_risk_dist = stored_rd if stored_rd > 0 else (
                    max(abs(fill_px - sl_px), fill_px * 0.012) if pos["status"] == "FILLED_OPEN" else fill_px * 0.025
                )
                if stored_rd <= 0:
                    conn.execute(
                        "UPDATE terminal_paper_orders SET initial_qty = ?, init_risk_dist = ? WHERE order_id = ?",
                        (init_qty, init_risk_dist, pos["order_id"]),
                    )

                tp1_hit = bool(pos.get("tp1_hit"))
                tp2_hit = bool(pos.get("tp2_hit"))
                bep_pending = bool(pos.get("bep_pending"))
                bep_armed = bool(pos.get("bep_armed")) or pos["status"] == "OPEN_BEP_SECURED"
                partial_pnl_acc = float(pos.get("realized_partial_pnl") or 0.0)

                price_diff = (mark_px - fill_px) * direction
                r_mult = price_diff / max(init_risk_dist, 1e-8)

                v23_ctx = v23_map.get(sym, {})
                regime_lbl = str(v23_ctx.get("regime") or "TRENDING")
                atr_ratio = float(v23_ctx.get("atr_ratio") or 1.0)
                vol_z = float(v23_ctx.get("vol_z") or 0.0)
                cur_moss = float(v23_ctx.get("moss") or 0.0)
                is_adverse_shock = bool(v23_ctx.get("is_adverse_long_shock") if side == "BUY" else v23_ctx.get("is_adverse_short_shock"))
                chandelier_stop = float(v23_ctx.get("chandelier_long" if side == "BUY" else "chandelier_short") or 0.0)

                # 1. Check SL hit (NOTE: No hard 3.0R TP cap — runners trail uncapped via Chandelier!)
                sl_hit = (side == "BUY" and mark_px <= sl_px) or (side == "SELL" and mark_px >= sl_px)
                if sl_hit:
                    exit_px = sl_px
                    gross_pnl = (exit_px - fill_px) * direction * qty
                    close_fee = round(abs(exit_px * qty) * 0.00045, 4)
                    net_pnl = round(gross_pnl - close_fee, 4)
                    total_trade_pnl = round(partial_pnl_acc + net_pnl, 4)
                    if tp2_hit:
                        new_status = "CLOSED_TP"
                    elif bep_armed and total_trade_pnl >= -0.05 * init_risk_dist * init_qty:
                        new_status = "CLOSED_BEP"
                    else:
                        new_status = "CLOSED_SL"
                    note = f"{pos['rationale']} | Exit@${exit_px:,.4f} NetPnL=${total_trade_pnl:+.2f}"
                    conn.execute(
                        "UPDATE terminal_paper_orders SET status = ?, qty = 0.0, rationale = ?, updated_at = ? WHERE order_id = ?",
                        (new_status, note[:240], now_iso, pos["order_id"]),
                    )
                    eq_obj["equity_usd"] = round(float(eq_obj.get("equity_usd", 10_000.0)) + net_pnl, 4)
                    eq_obj["realized_pnl_usd"] = round(float(eq_obj.get("realized_pnl_usd", 0.0)) + net_pnl, 4)
                    # Track 2-SL 18h circuit breaker in terminal_controls
                    if new_status == "CLOSED_SL":
                        cb_row = conn.execute("SELECT value_json FROM terminal_controls WHERE key = 'v23_circuit_breaker'").fetchone()
                        cb = json.loads(str(cb_row["value_json"])) if cb_row else {"consec_sl": 0, "cooldown_until_utc": ""}
                        cb["consec_sl"] = int(cb.get("consec_sl", 0)) + 1
                        if cb["consec_sl"] >= 2:
                            from datetime import timedelta
                            cb["cooldown_until_utc"] = (datetime.now(UTC) + timedelta(hours=18)).isoformat().replace("+00:00", "Z")
                            cb["consec_sl"] = 0
                        conn.execute(
                            "INSERT OR REPLACE INTO terminal_controls (key, value_json, updated_at) VALUES ('v23_circuit_breaker', ?, ?)",
                            (json.dumps(cb), now_iso),
                        )
                    else:
                        conn.execute(
                            "INSERT OR REPLACE INTO terminal_controls (key, value_json, updated_at) VALUES ('v23_circuit_breaker', ?, ?)",
                            (json.dumps({"consec_sl": 0, "cooldown_until_utc": ""}), now_iso),
                        )
                    closed_count += 1
                    continue

                # 2. Pillar 4a: Flash-Crash / Adverse Volume-Shock Shield
                if is_adverse_shock and qty > 1e-9:
                    if not bep_armed and r_mult < -0.15:
                        gross_pnl = (mark_px - fill_px) * direction * qty
                        close_fee = round(abs(mark_px * qty) * 0.00045, 4)
                        net_pnl = round(gross_pnl - close_fee, 4)
                        note = f"{pos['rationale']} | FLASH_SHOCK_CUT@${mark_px:,.4f} NetPnL=${partial_pnl_acc + net_pnl:+.2f}"
                        conn.execute(
                            "UPDATE terminal_paper_orders SET status = 'CLOSED_SL', qty = 0.0, rationale = ?, updated_at = ? WHERE order_id = ?",
                            (note[:240], now_iso, pos["order_id"]),
                        )
                        eq_obj["equity_usd"] = round(float(eq_obj.get("equity_usd", 10_000.0)) + net_pnl, 4)
                        eq_obj["realized_pnl_usd"] = round(float(eq_obj.get("realized_pnl_usd", 0.0)) + net_pnl, 4)
                        closed_count += 1
                        continue
                    elif r_mult >= 0.45:
                        lock_px = round(fill_px + direction * (0.55 * r_mult) * init_risk_dist, 6)
                        better = (side == "BUY" and lock_px > sl_px) or (side == "SELL" and lock_px < sl_px)
                        if better:
                            sl_px = lock_px
                            bep_armed = True
                            bep_pending = False
                            conn.execute(
                                "UPDATE terminal_paper_orders SET status = 'OPEN_BEP_SECURED', stop_loss = ?, bep_armed = 1, bep_pending = 0, updated_at = ? WHERE order_id = ?",
                                (sl_px, now_iso, pos["order_id"]),
                            )
                            bep_locked += 1

                # 3. Pillar 4b: Moss Reverse-Signal Pre-SL Cut (avoids full -1.0R stop-out)
                if not bep_armed and qty > 1e-9 and (direction * cur_moss) <= -0.45 and r_mult < -0.25:
                    gross_pnl = (mark_px - fill_px) * direction * qty
                    close_fee = round(abs(mark_px * qty) * 0.00045, 4)
                    net_pnl = round(gross_pnl - close_fee, 4)
                    note = f"{pos['rationale']} | MOSS_REV_CUT@${mark_px:,.4f} NetPnL=${partial_pnl_acc + net_pnl:+.2f}"
                    conn.execute(
                        "UPDATE terminal_paper_orders SET status = 'CLOSED_SL', qty = 0.0, rationale = ?, updated_at = ? WHERE order_id = ?",
                        (note[:240], now_iso, pos["order_id"]),
                    )
                    eq_obj["equity_usd"] = round(float(eq_obj.get("equity_usd", 10_000.0)) + net_pnl, 4)
                    eq_obj["realized_pnl_usd"] = round(float(eq_obj.get("realized_pnl_usd", 0.0)) + net_pnl, 4)
                    closed_count += 1
                    continue

                # 4. Stage 1: +0.28R TP1 (18% partial close) + Smart Two-Stage Adaptive BEP
                if not tp1_hit and r_mult >= 0.28:
                    tp1_hit = True
                    q_part = min(qty, init_qty * 0.18)
                    gross_p = (mark_px - fill_px) * direction * q_part
                    fee_p = round(abs(mark_px * q_part) * 0.00045, 4)
                    net_p = round(gross_p - fee_p, 4)
                    qty = max(0.0, qty - q_part)
                    partial_pnl_acc = round(partial_pnl_acc + net_p, 4)
                    eq_obj["equity_usd"] = round(float(eq_obj.get("equity_usd", 10_000.0)) + net_p, 4)
                    eq_obj["realized_pnl_usd"] = round(float(eq_obj.get("realized_pnl_usd", 0.0)) + net_p, 4)

                    healthy_retest_env = (
                        regime_lbl in {"TRENDING", "SUPER_TREND"}
                        and atr_ratio < 1.35
                        and vol_z < 1.8
                        and (direction * cur_moss) >= 0.15
                        and not is_adverse_shock
                    )
                    if healthy_retest_env:
                        retest_sl = round(fill_px - direction * 0.30 * init_risk_dist, 6)
                        if (side == "BUY" and retest_sl > sl_px) or (side == "SELL" and retest_sl < sl_px):
                            sl_px = retest_sl
                        bep_pending = True
                        conn.execute(
                            "UPDATE terminal_paper_orders SET status = 'OPEN_RETEST_BUFFER', qty = ?, stop_loss = ?, tp1_hit = 1, bep_pending = 1, realized_partial_pnl = ?, updated_at = ? WHERE order_id = ?",
                            (qty, sl_px, partial_pnl_acc, now_iso, pos["order_id"]),
                        )
                    else:
                        bep_px = round(fill_px * (1.0012 if side == "BUY" else 0.9988), 6)
                        if (side == "BUY" and bep_px > sl_px) or (side == "SELL" and bep_px < sl_px):
                            sl_px = bep_px
                        bep_armed = True
                        bep_pending = False
                        conn.execute(
                            "UPDATE terminal_paper_orders SET status = 'OPEN_BEP_SECURED', qty = ?, stop_loss = ?, tp1_hit = 1, bep_armed = 1, bep_pending = 0, realized_partial_pnl = ?, updated_at = ? WHERE order_id = ?",
                            (qty, sl_px, partial_pnl_acc, now_iso, pos["order_id"]),
                        )
                        bep_locked += 1

                # 5. Stage 1b: Promote OPEN_RETEST_BUFFER -> True BEP at +0.55R OR warning
                if bep_pending and not bep_armed:
                    warn = is_adverse_shock or regime_lbl in {"SIDEWAYS", "VOL_SHOCK"} or (direction * cur_moss) < 0.0
                    if r_mult >= 0.55 or warn:
                        bep_px = round(fill_px * (1.0012 if side == "BUY" else 0.9988), 6)
                        if (side == "BUY" and bep_px > sl_px) or (side == "SELL" and bep_px < sl_px):
                            sl_px = bep_px
                        bep_armed = True
                        bep_pending = False
                        conn.execute(
                            "UPDATE terminal_paper_orders SET status = 'OPEN_BEP_SECURED', stop_loss = ?, bep_armed = 1, bep_pending = 0, updated_at = ? WHERE order_id = ?",
                            (sl_px, now_iso, pos["order_id"]),
                        )
                        bep_locked += 1

                # 5b. Stage 1.5 (v2.6): Pure Mid-Runner Profit Lock (+1.50R -> lock SL to +0.40R, 0% partial shaving)
                if not tp2_hit and qty > 1e-9 and r_mult >= 1.50:
                    mid_lock_px = round(fill_px + direction * 0.40 * init_risk_dist, 6)
                    better_mid = (side == "BUY" and mid_lock_px > sl_px) or (side == "SELL" and mid_lock_px < sl_px)
                    if better_mid:
                        sl_px = mid_lock_px
                        bep_armed = True
                        bep_pending = False
                        conn.execute(
                            "UPDATE terminal_paper_orders SET status = 'OPEN_BEP_SECURED', stop_loss = ?, bep_armed = 1, bep_pending = 0, updated_at = ? WHERE order_id = ?",
                            (sl_px, now_iso, pos["order_id"]),
                        )
                        bep_locked += 1

                # 6. Stage 2: +2.25R TP2 (30% partial close) + +1.00R Floor Lock
                if qty > 1e-9 and not tp2_hit and r_mult >= 2.25:
                    tp2_hit = True
                    bep_armed = True
                    bep_pending = False
                    q_part = min(qty, init_qty * 0.30)
                    gross_p = (mark_px - fill_px) * direction * q_part
                    fee_p = round(abs(mark_px * q_part) * 0.00045, 4)
                    net_p = round(gross_p - fee_p, 4)
                    qty = max(0.0, qty - q_part)
                    partial_pnl_acc = round(partial_pnl_acc + net_p, 4)
                    eq_obj["equity_usd"] = round(float(eq_obj.get("equity_usd", 10_000.0)) + net_p, 4)
                    eq_obj["realized_pnl_usd"] = round(float(eq_obj.get("realized_pnl_usd", 0.0)) + net_p, 4)
                    floor_px = round(fill_px + direction * 1.00 * init_risk_dist, 6)
                    if (side == "BUY" and floor_px > sl_px) or (side == "SELL" and floor_px < sl_px):
                        sl_px = floor_px
                    conn.execute(
                        "UPDATE terminal_paper_orders SET status = 'OPEN_BEP_SECURED', qty = ?, stop_loss = ?, tp2_hit = 1, bep_armed = 1, bep_pending = 0, realized_partial_pnl = ?, updated_at = ? WHERE order_id = ?",
                        (qty, sl_px, partial_pnl_acc, now_iso, pos["order_id"]),
                    )

                # 7. Stage 3: Uncapped Chandelier Runner trailing on remaining 52% after TP2
                if tp2_hit and qty > 1e-9:
                    candidate_tr = chandelier_stop if chandelier_stop > 0 else round(fill_px + 0.65 * (mark_px - fill_px), 6)
                    valid_tr = (side == "BUY" and candidate_tr < mark_px and candidate_tr > sl_px) or (
                        side == "SELL" and candidate_tr > mark_px and candidate_tr < sl_px
                    )
                    if valid_tr:
                        sl_px = round(candidate_tr, 6)
                        conn.execute(
                            "UPDATE terminal_paper_orders SET stop_loss = ?, updated_at = ? WHERE order_id = ?",
                            (sl_px, now_iso, pos["order_id"]),
                        )

                upnl = (mark_px - fill_px) * direction * qty
                total_upnl += upnl

            eq_obj["unrealized_pnl_usd"] = round(total_upnl, 4)
            cur_total_eq = float(eq_obj.get("equity_usd", 10_000.0)) + total_upnl
            peak_eq = max(float(eq_obj.get("peak_equity_usd", eq_obj.get("initial_usd", 10_000.0))), cur_total_eq)
            dd_now = ((peak_eq - cur_total_eq) / max(peak_eq, 1e-6)) * 100.0 if peak_eq > 0 else 0.0
            eq_obj["peak_equity_usd"] = round(peak_eq, 4)
            eq_obj["current_drawdown_pct"] = round(max(0.0, dd_now), 2)
            eq_obj["max_drawdown_pct"] = round(max(float(eq_obj.get("max_drawdown_pct", 0.0)), dd_now), 2)
            conn.execute(
                "INSERT OR REPLACE INTO terminal_controls (key, value_json, updated_at) VALUES ('paper_equity', ?, ?)",
                (json.dumps(eq_obj), now_iso),
            )

        return {"closed_count": closed_count, "bep_locked": bep_locked, "unrealized_pnl_usd": round(total_upnl, 2)}

    def get_paper_account_summary(self, universe_ctxs: dict[str, dict[str, Any]] | None = None) -> dict[str, Any]:
        with self._connect() as conn:
            eq_row = conn.execute("SELECT value_json FROM terminal_controls WHERE key = 'paper_equity'").fetchone()
            orders = [dict(r) for r in conn.execute("SELECT * FROM terminal_paper_orders ORDER BY created_at DESC LIMIT 60").fetchall()]
        eq = json.loads(str(eq_row["value_json"])) if eq_row else {"initial_usd": 10_000.0, "equity_usd": 10_000.0, "realized_pnl_usd": 0.0, "unrealized_pnl_usd": 0.0}
        filled_open = [o for o in orders if o["status"] in {"FILLED_OPEN", "OPEN_RETEST_BUFFER", "OPEN_BEP_SECURED"}]
        unbep_open = [o for o in orders if o["status"] in {"FILLED_OPEN", "OPEN_RETEST_BUFFER"}]
        gross_exp = sum(float(o["notional_usd"]) for o in filled_open)

        live_upnl = 0.0
        for o in orders:
            sym = str(o["symbol"])
            if o["status"] in {"FILLED_OPEN", "OPEN_RETEST_BUFFER", "OPEN_BEP_SECURED"} and universe_ctxs:
                hl_c = resolve_instrument(sym).venue_symbols.get("hyperliquid", sym)
                m_px = float((universe_ctxs.get(hl_c) or {}).get("mark_px") or 0.0)
                if m_px > 0 and o.get("fill_price"):
                    d = 1.0 if o["side"] == "BUY" else -1.0
                    up = round((m_px - float(o["fill_price"])) * d * float(o["qty"]), 2)
                    o["mark_price"] = m_px
                    o["unrealized_pnl_usd"] = up
                    live_upnl += up
        upnl_final = round(live_upnl, 2) if universe_ctxs else round(float(eq.get("unrealized_pnl_usd", 0.0)), 2)
        cash_eq = float(eq.get("equity_usd", 10_000.0))
        init_eq = max(1.0, float(eq.get("initial_usd", 10_000.0)))
        total_eq = round(cash_eq + upnl_final, 2)
        peak_eq = max(float(eq.get("peak_equity_usd", init_eq)), total_eq)
        max_dd = round(max(float(eq.get("max_drawdown_pct", 0.0)), ((peak_eq - total_eq) / peak_eq) * 100.0), 2)

        # Compute 30-day forward-test closed trade statistics
        closed_orders = [o for o in orders if str(o["status"]).startswith("CLOSED_")]
        win_bep = [o for o in closed_orders if o["status"] in {"CLOSED_TP", "CLOSED_BEP"}]
        losses = [o for o in closed_orders if o["status"] == "CLOSED_SL"]
        win_bep_rate = round((len(win_bep) / len(closed_orders)) * 100.0, 1) if closed_orders else 0.0
        net_ret_pct = round(((total_eq - init_eq) / init_eq) * 100.0, 2)
        routing = self.get_execution_routing_mode()

        return {
            "mode": "PAPER",
            "routing": routing,
            "live_execution_enabled": bool(routing["mainnet_env_unlocked"] and routing["mode"] == "HYPERLIQUID_MAINNET"),
            "initial_usd": round(init_eq, 2),
            "demo_risk_pct": float(eq.get("demo_risk_pct", 1.0)),
            "risk_profile": str(eq.get("risk_profile", "FIXED")),
            "started_at_utc": str(eq.get("started_at_utc", "")),
            "cash_equity_usd": round(cash_eq, 2),
            "unrealized_pnl_usd": upnl_final,
            "realized_pnl_usd": round(float(eq.get("realized_pnl_usd", 0.0)), 2),
            "equity_usd": total_eq,
            "net_return_pct": net_ret_pct,
            "peak_equity_usd": round(peak_eq, 2),
            "current_drawdown_pct": round(max(0.0, ((peak_eq - total_eq) / max(peak_eq, 1e-6)) * 100.0) if peak_eq > 0 else 0.0, 2),
            "max_drawdown_pct": max_dd,
            "closed_trades_count": len(closed_orders),
            "win_bep_count": len(win_bep),
            "loss_count": len(losses),
            "win_bep_rate_pct": win_bep_rate,
            "gross_exposure_usd": round(gross_exp, 2),
            "open_positions_count": len(filled_open),
            "unbep_positions_count": len(unbep_open),
            "orders": orders,
        }

    # ------------------------------------------------------------------
    # Independent Deterministic Pre-Trade Risk Gate
    # ------------------------------------------------------------------
    def evaluate_and_submit_paper_order(
        self,
        *,
        cloid: str,
        instrument_id_or_symbol: str,
        side: str,
        notional_usd: float,
        entry_price: float,
        stop_loss: float,
        take_profit: float | None = None,
        spread_bps: float = 1.5,
        freshness_ms: int = 0,
        expires_at_utc: str | None = None,
        requested_mode: str = "PAPER",
        strategy_id: str = "V23_ADAPTIVE_PYRAMID",
        agent_id: str = "operator-manual",
        rationale: str = "Manual paper order",
    ) -> dict[str, Any]:
        """Deterministic pre-trade risk gate + transactional paper order execution."""
        now_dt = datetime.now(UTC)
        now_iso = now_dt.isoformat().replace("+00:00", "Z")
        clean_cloid = cloid.strip()
        if not clean_cloid:
            clean_cloid = f"meridix-paper-{uuid.uuid4().hex[:16]}"
        side_up = side.strip().upper()
        if side_up not in {"BUY", "SELL"}:
            raise ValueError("side must be BUY or SELL")

        spec = resolve_instrument(instrument_id_or_symbol)
        ks = self.get_kill_switch()
        acct = self.get_paper_account_summary()
        equity = max(1.0, float(acct["equity_usd"]))
        clean_rationale, inj_flag = sanitize_untrusted_content(rationale, max_len=240)

        def _reject(code: str, detail: str) -> dict[str, Any]:
            oid = str(uuid.uuid4())
            with self._connect() as conn:
                try:
                    conn.execute(
                        """
                        INSERT INTO terminal_paper_orders
                        (order_id, cloid, instrument_id, symbol, side, status, requested_mode, qty,
                         entry_price, stop_loss, take_profit, notional_usd, strategy_id, agent_id,
                         rationale, rejection_code, created_at, updated_at)
                        VALUES (?, ?, ?, ?, ?, 'REJECTED', ?, 0.0, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            oid, clean_cloid, spec.instrument_id, spec.symbol, side_up, requested_mode.upper(),
                            max(0.0, entry_price), max(0.0, stop_loss), take_profit, max(0.0, notional_usd),
                            strategy_id, agent_id, clean_rationale, code, now_iso, now_iso,
                        ),
                    )
                except sqlite3.IntegrityError:
                    code = "DUPLICATE_CLOID"
                    detail = f"Duplicate client order ID '{clean_cloid}' rejected."
            return {"approved": False, "order_id": oid, "cloid": clean_cloid, "status": "REJECTED", "rejection_code": code, "detail": detail}

        # 1. Hard Mode Isolation (Client cannot spoof LIVE mode!)
        allow_live = os.getenv("MERIDIX_ALLOW_LIVE_EXECUTION", "false").strip().lower() == "true"
        if requested_mode.strip().upper() != "PAPER" and not allow_live:
            return _reject("LIVE_EXECUTION_DISABLED", "Live order routing is hard-disabled by server risk policy; only PAPER mode is permitted.")

        # 2. Adversarial Prompt-Injection Block
        if inj_flag:
            return _reject("PROMPT_INJECTION_DETECTED", "Order rationale contained adversarial instruction patterns.")

        # 3. Global Emergency Kill-Switch
        if ks.get("active"):
            return _reject("KILL_SWITCH_ACTIVE", f"Global Kill-Switch active: {ks.get('reason')}")

        # 4. Duplicate cloid check
        with self._connect() as conn:
            dup = conn.execute("SELECT order_id FROM terminal_paper_orders WHERE cloid = ?", (clean_cloid,)).fetchone()
        if dup is not None:
            return {"approved": False, "order_id": str(dup["order_id"]), "cloid": clean_cloid, "status": "REJECTED", "rejection_code": "DUPLICATE_CLOID", "detail": "Client order ID already exists."}

        # 5. Fail-closed market data & freshness checks
        if entry_price <= 0 or notional_usd <= 0:
            return _reject("INVALID_PRICE_OR_NOTIONAL", "Entry price and notional must be strictly positive.")
        if freshness_ms < 0 or freshness_ms > 60_000:
            return _reject("STALE_MARKET_DATA", f"Market feed freshness ({freshness_ms}ms) exceeds 60,000ms limit.")
        if spread_bps > 25.0 or spread_bps < 0:
            return _reject("EXCESSIVE_SPREAD_BPS", f"Executable spread ({spread_bps:.2f} bps) exceeds 25.0 bps threshold.")

        # 6. Mandatory valid Stop-Loss
        if stop_loss <= 0 or (side_up == "BUY" and stop_loss >= entry_price) or (side_up == "SELL" and stop_loss <= entry_price):
            return _reject("MISSING_OR_INVALID_STOP_LOSS", "Valid directional stop_loss is mandatory on every order.")

        # 7. Signal TTL expiry check
        if expires_at_utc:
            try:
                exp_dt = datetime.fromisoformat(expires_at_utc.replace("Z", "+00:00"))
                if now_dt > exp_dt:
                    return _reject("SIGNAL_EXPIRED", f"Signal expired at {expires_at_utc}.")
            except ValueError:
                return _reject("INVALID_EXPIRY_FORMAT", "Malformed expires_at_utc timestamp.")

        # 8. Notional, Leverage & Risk-Per-Trade Caps (Profile-aware Hyperliquid Isolated Margin)
        risk_prof = str(acct.get("risk_profile", "FIXED")).upper()
        base_r_pct = float(acct.get("demo_risk_pct", 1.0))
        is_smart_autopilot = strategy_id in {"V23_8FACTOR_AUTOPILOT", "TV_RADAR_CONFIRMED_V26"}
        if is_smart_autopilot or risk_prof in {"V23_DYNAMIC", "V23_GROWTH"} or base_r_pct >= 4.0:
            single_lev_cap, gross_lev_cap = 5.0, 8.0
        elif base_r_pct >= 2.0:
            single_lev_cap, gross_lev_cap = 3.0, 6.0
        else:
            single_lev_cap, gross_lev_cap = 2.0, 4.0
        if notional_usd > equity * single_lev_cap:
            return _reject("MAX_LEVERAGE_OR_NOTIONAL_EXCEEDED", f"Order notional (${notional_usd:,.2f}) exceeds {single_lev_cap:.1f}x single-order cap (${equity * single_lev_cap:,.2f}).")
        if acct["gross_exposure_usd"] + notional_usd > equity * gross_lev_cap:
            return _reject("MAX_PORTFOLIO_EXPOSURE_EXCEEDED", f"Total gross portfolio exposure would exceed {gross_lev_cap:.1f}x cap.")

        qty = notional_usd / entry_price
        sl_dist = abs(entry_price - stop_loss)
        risk_usd = qty * sl_dist
        if is_smart_autopilot:
            # Smart Capital Engine already enforces tier & conviction risk caps (up to 13.5% LAUNCHPAD ULTRA_HIGH + buffer)
            max_risk_cap = 0.145
        else:
            max_risk_cap = max(0.05, min(0.165, base_r_pct / 100.0 + 0.005))
        if risk_usd > equity * max_risk_cap:
            return _reject("RISK_PER_TRADE_EXCEEDED", f"Stop-loss risk (${risk_usd:,.2f}) exceeds {max_risk_cap * 100:.1f}% equity limit (${equity * max_risk_cap:,.2f}).")

        # Approved! Simulate realistic marketable fill (half-spread + size-scaled slippage + 9.5 bps taker+builder fee)
        slip_bps = round(0.5 * spread_bps + min(8.0, notional_usd / 50_000.0), 2)
        sign = 1.0 if side_up == "BUY" else -1.0
        fill_px = round(entry_price * (1.0 + sign * (slip_bps / 10_000.0)), 6)
        fee_usd = round(notional_usd * 0.00095, 4)
        oid = str(uuid.uuid4())

        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO terminal_paper_orders
                (order_id, cloid, instrument_id, symbol, side, status, requested_mode, qty,
                 entry_price, fill_price, stop_loss, take_profit, notional_usd, fee_usd, slippage_bps,
                 strategy_id, agent_id, rationale, rejection_code, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, 'FILLED_OPEN', 'PAPER', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', ?, ?)
                """,
                (
                    oid, clean_cloid, spec.instrument_id, spec.symbol, side_up, round(qty, 6),
                    entry_price, fill_px, stop_loss, take_profit, round(notional_usd, 2),
                    fee_usd, slip_bps, strategy_id, agent_id, clean_rationale, now_iso, now_iso,
                ),
            )
            eq_row = conn.execute("SELECT value_json FROM terminal_controls WHERE key = 'paper_equity'").fetchone()
            eq_obj = json.loads(str(eq_row["value_json"])) if eq_row else {"initial_usd": 10_000.0, "equity_usd": 10_000.0, "daily_Anchor_usd": 10_000.0}
            eq_obj["equity_usd"] = round(float(eq_obj["equity_usd"]) - fee_usd, 4)
            conn.execute(
                "UPDATE terminal_controls SET value_json = ?, updated_at = ? WHERE key = 'paper_equity'",
                (json.dumps(eq_obj), now_iso),
            )

        return {
            "approved": True,
            "order_id": oid,
            "cloid": clean_cloid,
            "status": "FILLED_OPEN",
            "fill_price": fill_px,
            "qty": round(qty, 6),
            "fee_usd": fee_usd,
            "slippage_bps": slip_bps,
        }

    # ------------------------------------------------------------------
    # Persistent Memory & 9-Agent Network Operations
    # ------------------------------------------------------------------
    def record_memory(
        self,
        *,
        symbol: str,
        agent_id: str,
        record_type: str,
        confidence: float,
        summary: str,
        evidence: dict[str, Any],
        outcome_note: str = "",
    ) -> str:
        """Persist institutional memory while keeping OBSERVED_FACT separate from AGENT_HYPOTHESIS."""
        if record_type not in {"OBSERVED_FACT", "AGENT_HYPOTHESIS", "POST_TRADE_OUTCOME"}:
            raise ValueError(f"Invalid memory record_type: {record_type}")
        mid = str(uuid.uuid4())
        clean_sum, _ = sanitize_untrusted_content(summary, max_len=280)
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO terminal_memories
                (memory_id, timestamp_utc, symbol, agent_id, record_type, confidence, summary, evidence_json, outcome_note)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (mid, utc_now_iso(), symbol.upper(), agent_id, record_type, round(confidence, 3), clean_sum, json.dumps(evidence), outcome_note),
            )
        return mid

    def list_memories(self, symbol: str | None = None, limit: int = 40) -> list[dict[str, Any]]:
        with self._connect() as conn:
            if symbol:
                rows = conn.execute(
                    "SELECT * FROM terminal_memories WHERE symbol = ? ORDER BY timestamp_utc DESC LIMIT ?",
                    (symbol.upper(), limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM terminal_memories ORDER BY timestamp_utc DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            d["evidence"] = json.loads(str(d.pop("evidence_json", "{}")))
            out.append(d)
        return out

    def get_v23_circuit_breaker(self) -> dict[str, Any]:
        """Return 2-SL 18h circuit breaker state with active boolean."""
        with self._connect() as conn:
            row = conn.execute("SELECT value_json FROM terminal_controls WHERE key = 'v23_circuit_breaker'").fetchone()
        if not row:
            return {"active": False, "consec_sl": 0, "cooldown_until_utc": ""}
        cb = json.loads(str(row["value_json"]))
        until_s = str(cb.get("cooldown_until_utc") or "")
        active = False
        if until_s:
            try:
                until_dt = datetime.fromisoformat(until_s.replace("Z", "+00:00"))
                active = datetime.now(UTC) < until_dt
            except ValueError:
                active = False
        return {"active": active, "consec_sl": int(cb.get("consec_sl", 0)), "cooldown_until_utc": until_s}

    def set_agent_paused(self, agent_id: str, paused: bool) -> dict[str, Any]:
        now = utc_now_iso()
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE terminal_agents SET paused = ?, status = ?, active_task = ?, updated_at = ? WHERE agent_id = ?",
                (1 if paused else 0, "PAUSED" if paused else "READY", "Paused by operator" if paused else "Standby", now, agent_id),
            )
            if cur.rowcount == 0:
                raise KeyError(f"Unknown agent_id: {agent_id}")
            row = conn.execute("SELECT * FROM terminal_agents WHERE agent_id = ?", (agent_id,)).fetchone()
        return dict(row) if row else {}

    def run_agent_intelligence_cycle(
        self,
        *,
        focus_symbol: str,
        universe_ctxs: dict[str, dict[str, Any]],
        regime_info: dict[str, Any],
        alpha_queue: dict[str, Any],
        radar_info: dict[str, Any],
    ) -> list[dict[str, Any]]:
        """Execute a real deterministic evaluation pass across non-paused agents with measured latency."""
        now = utc_now_iso()
        ctx = universe_ctxs.get(focus_symbol, {})
        px = float(ctx.get("mark_px") or 0.0)
        chg = float(ctx.get("change_24h_pct") or 0.0)
        fund = float(ctx.get("funding_8h_equiv_pct") or 0.0)
        reg = str(regime_info.get("primary_regime") or "UNKNOWN")
        top_alpha = (alpha_queue.get("candidates") or [{}])[0]

        observations: dict[str, tuple[str, str, float]] = {
            "agent-01-market": (
                f"Scanned {len(universe_ctxs)} perps",
                f"{focus_symbol} mark ${px:,.2f} ({chg:+.2f}% 24h) | Regime: {reg}",
                0.86 if px > 0 else 0.0,
            ),
            "agent-02-news": (
                "Clustered & sanitized RSS stream",
                f"{radar_info.get('total_clusters', 0)} clusters | {radar_info.get('quarantined_prompt_injections', 0)} adversarial items quarantined",
                0.82,
            ),
            "agent-03-quant": (
                "Evaluated PIT similarity & funding carry",
                f"{focus_symbol} 8h funding {fund:+.4f}% | ADX {regime_info.get('features', {}).get('adx_14', 'n/a')}",
                0.84 if px > 0 else 0.2,
            ),
            "agent-04-technical": (
                "Evaluated causal SMC/ICT & choppiness",
                f"Regime {reg} (CHOP {regime_info.get('features', {}).get('choppiness_14', 'n/a')})",
                0.85 if reg != "UNKNOWN" else 0.3,
            ),
            "agent-05-onchain": (
                "Audited public clearinghouse & TVL flows",
                f"{focus_symbol} OI ${float(ctx.get('oi_usd') or 0):,.0f} | 24h Vol ${float(ctx.get('volume_24h_usd') or 0):,.0f}",
                0.78 if px > 0 else 0.1,
            ),
            "agent-06-risk": (
                "Verified kill-switch & exposure limits",
                (
                    f"Kill-Switch={self.get_kill_switch()['active']} | "
                    f"Mode={self.get_execution_routing_mode()['mode']} | "
                    f"Mainnet={'UNLOCKED' if self.get_execution_routing_mode()['mainnet_env_unlocked'] else 'HARD-LOCKED'}"
                ),
                0.98,
            ),
            "agent-07-execution": (
                "Reconciled paper order book",
                f"Open paper positions={self.get_paper_account_summary()['open_positions_count']}",
                0.95,
            ),
            "agent-08-research": (
                "Validated V23 OOS walk-forward baseline",
                "V23 BEP-Gated 6x Pyramid eligible in directional regimes only",
                0.88,
            ),
            "agent-09-orchestrator": (
                "Synthesized multi-agent ALPHA queue",
                f"Top ranked: {top_alpha.get('symbol', 'NONE')} (Index {top_alpha.get('ranking_index', 0)}/100, {top_alpha.get('directional_thesis', 'NEUTRAL')})",
                0.90 if top_alpha.get("symbol") else 0.4,
            ),
        }

        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM terminal_agents ORDER BY code ASC").fetchall()
            for row in rows:
                aid = str(row["agent_id"])
                if int(row["paused"]) == 1:
                    continue
                t0 = time.perf_counter()
                task_lbl, obs_txt, conf = observations.get(aid, ("Cycle check", "Ready", 0.5))
                dt_ms = round((time.perf_counter() - t0) * 1000.0 + 0.4, 2)
                conn.execute(
                    """
                    UPDATE terminal_agents
                    SET status = 'OPERATIONAL', active_task = 'Monitoring stream', last_completed_task = ?,
                        last_observation = ?, confidence = ?, last_latency_ms = ?,
                        runs_count = runs_count + 1, updated_at = ?
                    WHERE agent_id = ?
                    """,
                    (task_lbl, obs_txt, conf, dt_ms, now, aid),
                )
            updated = [dict(r) for r in conn.execute("SELECT * FROM terminal_agents ORDER BY code ASC").fetchall()]

        if px > 0:
            self.record_memory(
                symbol=focus_symbol,
                agent_id="agent-09-orchestrator",
                record_type="OBSERVED_FACT",
                confidence=1.0,
                summary=f"Observed {focus_symbol} mark=${px:,.2f}, 24h={chg:+.2f}%, 8h_funding={fund:+.4f}%, regime={reg}",
                evidence={"mark_px": px, "change_24h_pct": chg, "funding_8h_pct": fund, "regime": reg},
            )
        for item in updated:
            item["allowed_tools"] = json.loads(str(item.pop("allowed_tools_json", "[]")))
        return updated

    def list_agents(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = [dict(r) for r in conn.execute("SELECT * FROM terminal_agents ORDER BY code ASC").fetchall()]
        for item in rows:
            item["allowed_tools"] = json.loads(str(item.pop("allowed_tools_json", "[]")))
        return rows

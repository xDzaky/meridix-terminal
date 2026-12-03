"""MERIDIX Multi-User Non-Custodial Platform Store (SQLite WAL local mirror of Supabase RLS Schema).

Supports:
- 3 RBAC Roles: SUPER_ADMIN, TRADER_PRO, TRADER_FREE
- Non-custodial per-user wallet connections (user_main_address + trade-only agent wallet + ApproveBuilderFee)
- Per-user bot configs (bot_enabled, strategy_mode, risk_per_trade_pct, max_leverage, enabled_assets)
- Per-user executed positions & Global Emergency Kill-Switch
"""

from __future__ import annotations

import json
import secrets
import sqlite3
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from src.meridix.crypto_vault import (
    DEFAULT_BUILDER_FEE_TENTHS_BPS,
    MERIDIX_BUILDER_WALLET,
    encrypt_agent_key,
)
from src.meridix.supabase_store import get_supabase_client

RoleType = Literal["SUPER_ADMIN", "TRADER_PRO", "TRADER_FREE"]
DEFAULT_MERIDIX_DB = Path("data/meridix_platform.sqlite3")

MERIDIX_DDL = """
CREATE TABLE IF NOT EXISTS profiles (
    id TEXT PRIMARY KEY,
    email TEXT UNIQUE,
    wallet_address TEXT UNIQUE,
    role TEXT NOT NULL DEFAULT 'TRADER_FREE' CHECK (role IN ('SUPER_ADMIN', 'TRADER_PRO', 'TRADER_FREE')),
    telegram_chat_id TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS user_wallet_connections (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    network TEXT NOT NULL DEFAULT 'HYPERLIQUID_TESTNET' CHECK (network IN ('HYPERLIQUID_TESTNET', 'HYPERLIQUID_MAINNET')),
    user_main_address TEXT NOT NULL,
    agent_public_address TEXT NOT NULL,
    encrypted_agent_private_key TEXT NOT NULL,
    builder_fee_approved INTEGER NOT NULL DEFAULT 0,
    approved_max_fee_bps INTEGER NOT NULL DEFAULT 50,
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    UNIQUE(user_id, network)
);

CREATE TABLE IF NOT EXISTS user_bot_configs (
    user_id TEXT PRIMARY KEY REFERENCES profiles(id) ON DELETE CASCADE,
    bot_enabled INTEGER NOT NULL DEFAULT 0,
    strategy_mode TEXT NOT NULL DEFAULT 'V21_DUAL_MODE_2027',
    enabled_assets_json TEXT NOT NULL DEFAULT '["BTC/USDT","XAU/USD","ETH/USDT"]',
    risk_per_trade_pct REAL NOT NULL DEFAULT 5.0,
    max_leverage INTEGER NOT NULL DEFAULT 5,
    daily_loss_limit_pct REAL NOT NULL DEFAULT 5.0,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS user_positions (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    asset TEXT NOT NULL,
    side TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'OPEN_INITIAL',
    entry_price REAL NOT NULL,
    current_sl REAL NOT NULL,
    qty_initial REAL NOT NULL,
    qty_remaining REAL NOT NULL,
    realized_pnl_usd REAL NOT NULL DEFAULT 0.0,
    builder_fee_paid_usd REAL NOT NULL DEFAULT 0.0,
    exit_reason TEXT,
    opened_at TEXT NOT NULL,
    closed_at TEXT
);

CREATE TABLE IF NOT EXISTS platform_controls (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""


class MeridixPlatformStore:
    """SQLite WAL store mirroring MERIDIX Supabase PostgreSQL + RLS tables."""

    def __init__(self, db_path: Path | str = DEFAULT_MERIDIX_DB) -> None:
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
            conn.executescript(MERIDIX_DDL)
            conn.execute(
                """
                INSERT OR IGNORE INTO platform_controls (key, value_json, updated_at)
                VALUES ('global_kill_switch', ?, ?)
                """,
                (json.dumps({"active": False, "reason": ""}), now),
            )
            # Seed default SUPER_ADMIN profile for local owner terminal
            conn.execute(
                """
                INSERT OR IGNORE INTO profiles (id, email, wallet_address, role, created_at)
                VALUES ('owner-super-admin', 'owner@meridix.io', ?, 'SUPER_ADMIN', ?)
                """,
                (MERIDIX_BUILDER_WALLET, now),
            )
            conn.execute(
                """
                INSERT OR IGNORE INTO user_bot_configs (user_id, bot_enabled, strategy_mode, risk_per_trade_pct, max_leverage, updated_at)
                VALUES ('owner-super-admin', 1, 'V21_DUAL_MODE_2027', 5.0, 10, ?)
                """,
                (now,),
            )

    def create_user(
        self,
        *,
        email: str,
        wallet_address: str | None = None,
        role: RoleType = "TRADER_FREE",
    ) -> dict[str, Any]:
        uid = str(uuid.uuid4())
        now = datetime.now(UTC).isoformat()
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO profiles (id, email, wallet_address, role, created_at) VALUES (?, ?, ?, ?, ?)",
                (uid, email, wallet_address, role, now),
            )
            conn.execute(
                "INSERT INTO user_bot_configs (user_id, updated_at) VALUES (?, ?)",
                (uid, now),
            )
        return {"id": uid, "email": email, "wallet_address": wallet_address, "role": role}

    def connect_non_custodial_wallet(
        self,
        *,
        user_id: str,
        user_main_address: str,
        network: Literal["HYPERLIQUID_TESTNET", "HYPERLIQUID_MAINNET"] = "HYPERLIQUID_TESTNET",
        builder_fee_approved: bool = True,
        approved_max_fee_bps: int = DEFAULT_BUILDER_FEE_TENTHS_BPS,
    ) -> dict[str, Any]:
        """Step 1-3 Non-Custodial Onboarding: generate trade-only agent key, encrypt via AES-256-GCM, upgrade to TRADER_PRO."""
        now = datetime.now(UTC).isoformat()
        agent_priv = "0x" + secrets.token_hex(32)
        agent_pub = "0x" + secrets.token_hex(20)
        enc_key = encrypt_agent_key(agent_priv)
        conn_id = str(uuid.uuid4())

        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO user_wallet_connections
                (id, user_id, network, user_main_address, agent_public_address, encrypted_agent_private_key,
                 builder_fee_approved, approved_max_fee_bps, is_active, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
                ON CONFLICT(user_id, network) DO UPDATE SET
                    user_main_address=excluded.user_main_address,
                    agent_public_address=excluded.agent_public_address,
                    encrypted_agent_private_key=excluded.encrypted_agent_private_key,
                    builder_fee_approved=excluded.builder_fee_approved,
                    approved_max_fee_bps=excluded.approved_max_fee_bps,
                    is_active=1
                """,
                (
                    conn_id,
                    user_id,
                    network,
                    user_main_address,
                    agent_pub,
                    enc_key,
                    int(builder_fee_approved),
                    approved_max_fee_bps,
                    now,
                ),
            )
            # Upgrade TRADER_FREE -> TRADER_PRO once wallet + builder fee approved
            if builder_fee_approved:
                conn.execute(
                    "UPDATE profiles SET role = 'TRADER_PRO', wallet_address = COALESCE(wallet_address, ?) WHERE id = ? AND role = 'TRADER_FREE'",
                    (user_main_address, user_id),
                )

        return {
            "user_id": user_id,
            "network": network,
            "user_main_address": user_main_address,
            "agent_public_address": agent_pub,
            "builder_wallet": MERIDIX_BUILDER_WALLET,
            "builder_fee_approved": builder_fee_approved,
            "approved_max_fee_bps": approved_max_fee_bps,
        }

    def update_bot_config(
        self,
        *,
        user_id: str,
        bot_enabled: bool,
        strategy_mode: str = "V21_DUAL_MODE_2027",
        risk_per_trade_pct: float = 5.0,
        max_leverage: int = 10,
        enabled_assets: list[str] | None = None,
    ) -> dict[str, Any]:
        now = datetime.now(UTC).isoformat()
        assets = enabled_assets or ["BTC/USDT", "XAU/USD", "ETH/USDT"]
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO user_bot_configs
                (user_id, bot_enabled, strategy_mode, enabled_assets_json, risk_per_trade_pct, max_leverage, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    bot_enabled=excluded.bot_enabled,
                    strategy_mode=excluded.strategy_mode,
                    enabled_assets_json=excluded.enabled_assets_json,
                    risk_per_trade_pct=excluded.risk_per_trade_pct,
                    max_leverage=excluded.max_leverage,
                    updated_at=excluded.updated_at
                """,
                (user_id, int(bot_enabled), strategy_mode, json.dumps(assets), float(risk_per_trade_pct), int(max_leverage), now),
            )
        return {
            "user_id": user_id,
            "bot_enabled": bot_enabled,
            "strategy_mode": strategy_mode,
            "risk_per_trade_pct": risk_per_trade_pct,
            "max_leverage": max_leverage,
            "enabled_assets": assets,
        }

    def set_global_kill_switch(self, *, active: bool, reason: str = "", actor_role: str = "SUPER_ADMIN") -> dict[str, Any]:
        if actor_role != "SUPER_ADMIN":
            raise PermissionError("Only SUPER_ADMIN may toggle the Global Emergency Kill-Switch.")
        now = datetime.now(UTC).isoformat()
        payload = {"active": bool(active), "reason": reason, "updated_at": now}
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO platform_controls (key, value_json, updated_at) VALUES ('global_kill_switch', ?, ?)",
                (json.dumps(payload), now),
            )
        sb = get_supabase_client()
        if sb.is_ready:
            sb.upsert(
                "platform_controls",
                {"key": "global_kill_switch", "value_json": payload, "updated_at": now},
                on_conflict="key",
            )
        return payload

    def get_global_kill_switch(self) -> dict[str, Any]:
        with self._connect() as conn:
            row = conn.execute("SELECT value_json FROM platform_controls WHERE key = 'global_kill_switch'").fetchone()
        return json.loads(row["value_json"]) if row else {"active": False, "reason": ""}

    def get_active_pro_subscribers(self, asset: str) -> list[dict[str, Any]]:
        """Return all active TRADER_PRO / SUPER_ADMIN users subscribed to `asset` with approved wallets."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT p.id AS user_id, p.role, c.strategy_mode, c.enabled_assets_json,
                       c.risk_per_trade_pct, c.max_leverage, c.daily_loss_limit_pct,
                       w.network, w.user_main_address, w.agent_public_address,
                       w.encrypted_agent_private_key, w.builder_fee_approved, w.approved_max_fee_bps
                FROM profiles p
                JOIN user_bot_configs c ON c.user_id = p.id
                JOIN user_wallet_connections w ON w.user_id = p.id AND w.is_active = 1
                WHERE p.role IN ('TRADER_PRO', 'SUPER_ADMIN')
                  AND c.bot_enabled = 1
                  AND w.builder_fee_approved = 1
                """
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            item = dict(r)
            assets = json.loads(item.pop("enabled_assets_json", "[]"))
            if asset in assets:
                item["enabled_assets"] = assets
                out.append(item)
        return out

    def record_position(
        self,
        *,
        user_id: str,
        asset: str,
        side: str,
        entry_price: float,
        current_sl: float,
        qty_initial: float,
        realized_pnl_usd: float = 0.0,
        builder_fee_paid_usd: float = 0.0,
        state: str = "OPEN_INITIAL",
        exit_reason: str | None = None,
    ) -> dict[str, Any]:
        pid = str(uuid.uuid4())
        now = datetime.now(UTC).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO user_positions
                (id, user_id, asset, side, state, entry_price, current_sl, qty_initial, qty_remaining,
                 realized_pnl_usd, builder_fee_paid_usd, exit_reason, opened_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    pid, user_id, asset, side, state, entry_price, current_sl, qty_initial, qty_initial,
                    realized_pnl_usd, builder_fee_paid_usd, exit_reason, now,
                ),
            )
        return {"id": pid, "user_id": user_id, "asset": asset, "side": side, "state": state}

    def get_platform_overview(self, user_id: str = "owner-super-admin") -> dict[str, Any]:
        with self._connect() as conn:
            profile = conn.execute("SELECT id, email, wallet_address, role FROM profiles WHERE id = ?", (user_id,)).fetchone()
            cfg = conn.execute("SELECT * FROM user_bot_configs WHERE user_id = ?", (user_id,)).fetchone()
            wallet = conn.execute(
                "SELECT network, user_main_address, agent_public_address, builder_fee_approved, approved_max_fee_bps FROM user_wallet_connections WHERE user_id = ? AND is_active = 1 LIMIT 1",
                (user_id,),
            ).fetchone()
            stats = conn.execute(
                """
                SELECT
                    (SELECT COUNT(*) FROM profiles) AS total_users,
                    (SELECT COUNT(*) FROM user_bot_configs WHERE bot_enabled = 1) AS active_bots,
                    (SELECT COALESCE(SUM(builder_fee_paid_usd), 0.0) FROM user_positions) AS total_builder_fee_usd
                """
            ).fetchone()
            recent_pos = [
                dict(r)
                for r in conn.execute(
                    "SELECT asset, side, state, entry_price, realized_pnl_usd, builder_fee_paid_usd, exit_reason, opened_at FROM user_positions ORDER BY opened_at DESC LIMIT 8"
                ).fetchall()
            ]

        return {
            "brand": "MERIDIX",
            "builder_wallet": MERIDIX_BUILDER_WALLET,
            "builder_fee_bps": DEFAULT_BUILDER_FEE_TENTHS_BPS,
            "kill_switch": self.get_global_kill_switch(),
            "supabase": get_supabase_client().get_status(),
            "profile": dict(profile) if profile else {"id": user_id, "role": "SUPER_ADMIN", "wallet_address": MERIDIX_BUILDER_WALLET},
            "bot_config": {
                **dict(cfg),
                "bot_enabled": bool(cfg["bot_enabled"]),
                "enabled_assets": json.loads(cfg["enabled_assets_json"]),
            } if cfg else {},
            "wallet_connection": dict(wallet) if wallet else None,
            "stats": dict(stats) if stats else {},
            "recent_positions": recent_pos,
        }

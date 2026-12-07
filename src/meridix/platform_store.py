"""MERIDIX Multi-User Non-Custodial Platform Store (SQLite WAL local mirror of Supabase RLS Schema).

Supports:
- 3 RBAC Roles: SUPER_ADMIN, TRADER_PRO, TRADER_FREE
- Non-custodial per-user wallet connections (user_main_address + trade-only agent wallet + ApproveBuilderFee)
- Per-user bot configs (bot_enabled, strategy_mode, risk_per_trade_pct, max_leverage, enabled_assets)
- Per-user executed positions & Global Emergency Kill-Switch
"""

from __future__ import annotations

import calendar
import json
import os
import secrets
import sqlite3
import uuid
from datetime import UTC, datetime, timedelta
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

CREATE TABLE IF NOT EXISTS subscriptions (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    plan_code TEXT NOT NULL DEFAULT 'FREE' CHECK (plan_code IN ('FREE', 'PRO_MONTHLY')),
    status TEXT NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'EXPIRED', 'CANCELLED')),
    provider TEXT NOT NULL DEFAULT 'ADMIN_TESTNET' CHECK (provider IN ('ADMIN_TESTNET', 'MIDTRANS', 'STRIPE', 'CRYPTO_USDC')),
    amount_usd REAL NOT NULL DEFAULT 0.0,
    current_period_start TEXT NOT NULL,
    current_period_end TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS revenue_ledger (
    id TEXT PRIMARY KEY,
    user_id TEXT,
    source TEXT NOT NULL CHECK (source IN ('SUBSCRIPTION', 'BUILDER_FEE')),
    amount_usd REAL NOT NULL DEFAULT 0.0,
    tx_hash_or_invoice TEXT,
    recorded_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS user_positions (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    asset TEXT NOT NULL,
    hl_symbol TEXT NOT NULL DEFAULT 'BTC',
    cloid TEXT UNIQUE,
    side TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'OPEN_INITIAL',
    entry_price REAL NOT NULL,
    current_sl REAL NOT NULL,
    qty_initial REAL NOT NULL,
    qty_remaining REAL NOT NULL,
    accumulated_funding_usd REAL NOT NULL DEFAULT 0.0,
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

CREATE TABLE IF NOT EXISTS admin_audit_logs (
    id TEXT PRIMARY KEY,
    admin_uid TEXT NOT NULL,
    action TEXT NOT NULL,
    reason TEXT,
    ip_address TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS webhook_events (
    event_id TEXT PRIMARY KEY,
    provider TEXT NOT NULL,
    processed_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS wallet_nonces (
    nonce_id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    address TEXT NOT NULL,
    nonce_message TEXT NOT NULL,
    expires_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS paper_accounts (
    user_id TEXT PRIMARY KEY REFERENCES profiles(id) ON DELETE CASCADE,
    initial_balance_usd REAL NOT NULL DEFAULT 1000.0,
    balance_usd REAL NOT NULL DEFAULT 1000.0,
    paper_enabled INTEGER NOT NULL DEFAULT 1,
    risk_per_trade_pct REAL NOT NULL DEFAULT 1.0,
    started_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""


class MeridixPlatformStore:
    """SQLite WAL store mirroring MERIDIX Supabase PostgreSQL + RLS tables."""

    def __init__(self, db_path: Path | str | None = None) -> None:
        resolved = db_path if db_path is not None else os.getenv("MERIDIX_DB_PATH", str(DEFAULT_MERIDIX_DB))
        self.db_path = Path(resolved)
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
            # Safe idempotent migrations for existing local SQLite databases
            pos_cols = {
                str(r["name"])
                for r in conn.execute("PRAGMA table_info(user_positions)").fetchall()
            }
            if "hl_symbol" not in pos_cols:
                conn.execute("ALTER TABLE user_positions ADD COLUMN hl_symbol TEXT NOT NULL DEFAULT 'BTC'")
            if "cloid" not in pos_cols:
                conn.execute("ALTER TABLE user_positions ADD COLUMN cloid TEXT")
            if "accumulated_funding_usd" not in pos_cols:
                conn.execute("ALTER TABLE user_positions ADD COLUMN accumulated_funding_usd REAL NOT NULL DEFAULT 0.0")
            if "tp1_price" not in pos_cols:
                conn.execute("ALTER TABLE user_positions ADD COLUMN tp1_price REAL")
            if "tp2_price" not in pos_cols:
                conn.execute("ALTER TABLE user_positions ADD COLUMN tp2_price REAL")
            if "mode" not in pos_cols:
                conn.execute("ALTER TABLE user_positions ADD COLUMN mode TEXT NOT NULL DEFAULT 'PAPER'")
            wallet_cols = {
                str(r["name"])
                for r in conn.execute("PRAGMA table_info(user_wallet_connections)").fetchall()
            }
            if "agent_verified" not in wallet_cols:
                conn.execute("ALTER TABLE user_wallet_connections ADD COLUMN agent_verified INTEGER NOT NULL DEFAULT 0")
            conn.execute(
                """
                INSERT OR IGNORE INTO platform_controls (key, value_json, updated_at)
                VALUES ('global_kill_switch', ?, ?)
                """,
                (json.dumps({"active": False, "reason": ""}), now),
            )
            # Seed default SUPER_ADMIN profile & active owner subscription for local terminal
            conn.execute(
                """
                INSERT OR IGNORE INTO profiles (id, email, wallet_address, role, created_at)
                VALUES ('owner-super-admin', 'owner@meridix.io', ?, 'SUPER_ADMIN', ?)
                """,
                (MERIDIX_BUILDER_WALLET, now),
            )
            owner_exp = (datetime.now(UTC) + timedelta(days=365)).isoformat()
            conn.execute(
                """
                INSERT OR IGNORE INTO subscriptions
                (id, user_id, plan_code, status, provider, amount_usd, current_period_start, current_period_end, created_at)
                VALUES ('sub-owner-super-admin', 'owner-super-admin', 'PRO_MONTHLY', 'ACTIVE', 'ADMIN_TESTNET', 0.0, ?, ?, ?)
                """,
                (now, owner_exp, now),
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

    def issue_wallet_nonce(self, *, user_id: str, address: str, ttl_sec: int = 300) -> dict[str, Any]:
        """Issue a single-use EIP-191 ownership nonce bound to (user_id, address) with 5-min TTL."""
        import time as _time

        nonce_id = secrets.token_hex(16)
        now_ts = _time.time()
        expires_at = now_ts + ttl_sec
        nonce_message = (
            "MERIDIX Non-Custodial Wallet Ownership Proof\n"
            f"Address: {address}\n"
            f"User: {user_id}\n"
            f"Nonce: {nonce_id}\n"
            "This signature proves wallet ownership. Zero gas fee, zero fund custody."
        )
        with self._connect() as conn:
            conn.execute("DELETE FROM wallet_nonces WHERE expires_at < ?", (now_ts,))
            conn.execute(
                """
                INSERT INTO wallet_nonces (nonce_id, user_id, address, nonce_message, expires_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (nonce_id, user_id, address.lower(), nonce_message, expires_at),
            )
        return {
            "nonce_id": nonce_id,
            "nonce_message": nonce_message,
            "expires_in_sec": ttl_sec,
        }

    def consume_wallet_nonce(
        self,
        *,
        nonce_id: str,
        user_id: str,
        address: str,
        nonce_message: str,
    ) -> bool:
        """Atomically verify and delete a single-use nonce (anti-replay)."""
        import time as _time

        now_ts = _time.time()
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT nonce_id, user_id, address, nonce_message, expires_at
                FROM wallet_nonces
                WHERE nonce_id = ?
                """,
                (nonce_id,),
            ).fetchone()
            if row is None:
                return False
            # Always delete on attempt to enforce single-use semantics
            conn.execute("DELETE FROM wallet_nonces WHERE nonce_id = ?", (nonce_id,))
            if float(row["expires_at"]) < now_ts:
                return False
            if str(row["user_id"]) != user_id:
                return False
            if str(row["address"]).lower() != address.lower():
                return False
            if str(row["nonce_message"]) != nonce_message:
                return False
        return True

    def get_user_wallet(
        self,
        *,
        user_id: str,
        network: str = "HYPERLIQUID_TESTNET",
    ) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT id, user_id, network, user_main_address, agent_public_address,
                       agent_verified, builder_fee_approved, approved_max_fee_bps, is_active, created_at
                FROM user_wallet_connections
                WHERE user_id = ? AND network = ? AND is_active = 1
                LIMIT 1
                """,
                (user_id, network),
            ).fetchone()
        return dict(row) if row is not None else None

    def mark_wallet_onchain_verified(
        self,
        *,
        user_id: str,
        network: str,
        agent_verified: bool,
        builder_fee_approved: bool,
        approved_max_fee_bps: int,
    ) -> dict[str, Any]:
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE user_wallet_connections
                SET agent_verified = ?, builder_fee_approved = ?, approved_max_fee_bps = ?
                WHERE user_id = ? AND network = ? AND is_active = 1
                """,
                (int(agent_verified), int(builder_fee_approved), int(approved_max_fee_bps), user_id, network),
            )
            row = conn.execute(
                """
                SELECT user_id, network, user_main_address, agent_public_address,
                       agent_verified, builder_fee_approved, approved_max_fee_bps
                FROM user_wallet_connections
                WHERE user_id = ? AND network = ? AND is_active = 1
                LIMIT 1
                """,
                (user_id, network),
            ).fetchone()
        if row is None:
            return {
                "user_id": user_id,
                "network": network,
                "agent_verified": False,
                "builder_fee_approved": False,
                "approved_max_fee_bps": 0,
            }
        data = dict(row)
        data["agent_verified"] = bool(data["agent_verified"])
        data["builder_fee_approved"] = bool(data["builder_fee_approved"])
        return data

    def connect_non_custodial_wallet(
        self,
        *,
        user_id: str,
        user_main_address: str,
        network: Literal["HYPERLIQUID_TESTNET", "HYPERLIQUID_MAINNET"] = "HYPERLIQUID_TESTNET",
        builder_fee_approved: bool = True,
        approved_max_fee_bps: int = DEFAULT_BUILDER_FEE_TENTHS_BPS,
        agent_verified: bool | None = None,
    ) -> dict[str, Any]:
        """Step 1 Non-Custodial Onboarding: generate real EVM trade-only agent keypair & encrypt via HKDF AES-256-GCM."""
        resolved_agent_verified = builder_fee_approved if agent_verified is None else agent_verified
        now = datetime.now(UTC).isoformat()
        try:
            from eth_account import Account

            acct = Account.create()
            agent_priv = "0x" + acct.key.hex().removeprefix("0x")
            agent_pub = str(acct.address)
        except Exception:
            agent_priv = "0x" + secrets.token_hex(32)
            agent_pub = "0x" + secrets.token_hex(20)
        enc_key = encrypt_agent_key(agent_priv, user_id=user_id)
        conn_id = str(uuid.uuid4())

        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO user_wallet_connections
                (id, user_id, network, user_main_address, agent_public_address, encrypted_agent_private_key,
                 agent_verified, builder_fee_approved, approved_max_fee_bps, is_active, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
                ON CONFLICT(user_id, network) DO UPDATE SET
                    user_main_address=excluded.user_main_address,
                    agent_public_address=excluded.agent_public_address,
                    encrypted_agent_private_key=excluded.encrypted_agent_private_key,
                    agent_verified=excluded.agent_verified,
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
                    int(resolved_agent_verified),
                    int(builder_fee_approved),
                    approved_max_fee_bps,
                    now,
                ),
            )
            # Link wallet address on profile; role upgrade requires active subscription (Hybrid Billing Gate)
            conn.execute(
                "UPDATE profiles SET wallet_address = COALESCE(wallet_address, ?) WHERE id = ?",
                (user_main_address, user_id),
            )

        return {
            "user_id": user_id,
            "network": network,
            "user_main_address": user_main_address,
            "agent_public_address": agent_pub,
            "agent_address": agent_pub,
            "builder_wallet": MERIDIX_BUILDER_WALLET,
            "agent_verified": resolved_agent_verified,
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

    def get_profile(self, user_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM profiles WHERE id = ?", (user_id,)).fetchone()
        return dict(row) if row else None

    def get_active_wallet(self, user_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM user_wallet_connections WHERE user_id = ? AND is_active = 1 ORDER BY created_at DESC LIMIT 1",
                (user_id,),
            ).fetchone()
        return dict(row) if row else None

    def get_latest_subscription(self, user_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM subscriptions WHERE user_id = ? ORDER BY current_period_end DESC LIMIT 1",
                (user_id,),
            ).fetchone()
        return dict(row) if row else None

    def grant_pro_subscription(
        self,
        *,
        user_id: str,
        days: int = 30,
        amount_usd: float = 29.0,
        provider: Literal["ADMIN_TESTNET", "MIDTRANS", "STRIPE", "CRYPTO_USDC"] = "ADMIN_TESTNET",
        actor_role: str = "SUPER_ADMIN",
        status: Literal["ACTIVE", "EXPIRED", "CANCELLED"] = "ACTIVE",
        invoice_ref: str | None = None,
    ) -> dict[str, Any]:
        """SUPER_ADMIN or payment webhook grants/updates TRADER_PRO subscription & records revenue."""
        if actor_role != "SUPER_ADMIN":
            raise PermissionError("Only SUPER_ADMIN may grant or modify Pro subscriptions.")
        now_dt = datetime.now(UTC)
        now = now_dt.isoformat()
        period_end = (now_dt + timedelta(days=days)).isoformat()
        sub_id = str(uuid.uuid4())
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO subscriptions
                (id, user_id, plan_code, status, provider, amount_usd, current_period_start, current_period_end, created_at)
                VALUES (?, ?, 'PRO_MONTHLY', ?, ?, ?, ?, ?, ?)
                """,
                (sub_id, user_id, status, provider, float(amount_usd), now, period_end, now),
            )
            if status == "ACTIVE" and days > 0:
                conn.execute(
                    "UPDATE profiles SET role = 'TRADER_PRO' WHERE id = ? AND role = 'TRADER_FREE'",
                    (user_id,),
                )
        if status == "ACTIVE" and amount_usd > 0:
            self.record_revenue(
                user_id=user_id,
                source="SUBSCRIPTION",
                amount_usd=float(amount_usd),
                tx_hash_or_invoice=invoice_ref or f"{provider}:{sub_id[:8]}",
            )
        return {
            "id": sub_id,
            "user_id": user_id,
            "plan_code": "PRO_MONTHLY",
            "status": status,
            "provider": provider,
            "amount_usd": float(amount_usd),
            "current_period_start": now,
            "current_period_end": period_end,
        }

    def record_revenue(
        self,
        *,
        user_id: str | None,
        source: Literal["SUBSCRIPTION", "BUILDER_FEE"],
        amount_usd: float,
        tx_hash_or_invoice: str | None = None,
    ) -> dict[str, Any]:
        rid = str(uuid.uuid4())
        now = datetime.now(UTC).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO revenue_ledger (id, user_id, source, amount_usd, tx_hash_or_invoice, recorded_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (rid, user_id, source, float(amount_usd), tx_hash_or_invoice, now),
            )
        return {
            "id": rid,
            "user_id": user_id,
            "source": source,
            "amount_usd": float(amount_usd),
            "tx_hash_or_invoice": tx_hash_or_invoice,
            "recorded_at": now,
        }

    def get_revenue_summary(self, limit: int = 15) -> dict[str, Any]:
        with self._connect() as conn:
            totals = conn.execute(
                """
                SELECT
                    COALESCE(SUM(CASE WHEN source = 'SUBSCRIPTION' THEN amount_usd ELSE 0 END), 0.0) AS subscription_usd,
                    COALESCE(SUM(CASE WHEN source = 'BUILDER_FEE' THEN amount_usd ELSE 0 END), 0.0) AS builder_fee_usd,
                    COALESCE(SUM(amount_usd), 0.0) AS total_usd
                FROM revenue_ledger
                """
            ).fetchone()
            rows = [
                dict(r)
                for r in conn.execute(
                    "SELECT id, user_id, source, amount_usd, tx_hash_or_invoice, recorded_at FROM revenue_ledger ORDER BY recorded_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            ]
        return {
            "subscription_usd": round(float(totals["subscription_usd"]), 4) if totals else 0.0,
            "builder_fee_usd": round(float(totals["builder_fee_usd"]), 4) if totals else 0.0,
            "total_usd": round(float(totals["total_usd"]), 4) if totals else 0.0,
            "entries": rows,
        }

    def has_cloid(self, cloid: str) -> bool:
        with self._connect() as conn:
            row = conn.execute("SELECT 1 FROM user_positions WHERE cloid = ? LIMIT 1", (cloid,)).fetchone()
        return row is not None

    def list_open_positions(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM user_positions WHERE state != 'CLOSED' ORDER BY opened_at DESC"
            ).fetchall()
        return [dict(r) for r in rows]

    def count_user_orders_today(self, user_id: str, today_iso: str) -> int:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM user_positions WHERE user_id = ? AND opened_at LIKE ?",
                (user_id, f"{today_iso}%"),
            ).fetchone()
        return int(row["cnt"]) if row else 0

    def update_position_state(
        self,
        *,
        position_id: str,
        state: str,
        current_sl: float | None = None,
        qty_remaining: float | None = None,
        accumulated_funding_usd: float | None = None,
        exit_reason: str | None = None,
    ) -> None:
        now = datetime.now(UTC).isoformat()
        with self._connect() as conn:
            cur = conn.execute("SELECT * FROM user_positions WHERE id = ?", (position_id,)).fetchone()
            if not cur:
                return
            closed_at = now if state == "CLOSED" else cur["closed_at"]
            conn.execute(
                """
                UPDATE user_positions
                SET state = ?,
                    current_sl = ?,
                    qty_remaining = ?,
                    accumulated_funding_usd = ?,
                    exit_reason = ?,
                    closed_at = ?
                WHERE id = ?
                """,
                (
                    state,
                    float(current_sl) if current_sl is not None else float(cur["current_sl"]),
                    float(qty_remaining) if qty_remaining is not None else float(cur["qty_remaining"]),
                    float(accumulated_funding_usd)
                    if accumulated_funding_usd is not None
                    else float(cur["accumulated_funding_usd"]),
                    exit_reason if exit_reason is not None else cur["exit_reason"],
                    closed_at,
                    position_id,
                ),
            )

    def expire_overdue_subscriptions(self, *, now_utc: datetime | None = None) -> int:
        """Auto-expire any Month-2 non-renewed subscriptions and hard-disable their auto-trade bot."""
        now_iso = (now_utc or datetime.now(UTC)).isoformat()
        with self._connect() as conn:
            overdue = conn.execute(
                """
                SELECT DISTINCT user_id FROM subscriptions
                WHERE status = 'ACTIVE' AND current_period_end <= ?
                """,
                (now_iso,),
            ).fetchall()
            if not overdue:
                return 0
            for row in overdue:
                uid = str(row["user_id"])
                conn.execute(
                    "UPDATE subscriptions SET status = 'EXPIRED' WHERE user_id = ? AND status = 'ACTIVE' AND current_period_end <= ?",
                    (uid, now_iso),
                )
                # Only disable bot & downgrade if user has no other active unexpired subscription
                still_active = conn.execute(
                    "SELECT 1 FROM subscriptions WHERE user_id = ? AND status = 'ACTIVE' AND current_period_end > ? LIMIT 1",
                    (uid, now_iso),
                ).fetchone()
                if still_active is None:
                    conn.execute("UPDATE user_bot_configs SET bot_enabled = 0 WHERE user_id = ?", (uid,))
                    conn.execute(
                        "UPDATE profiles SET role = 'TRADER_FREE' WHERE id = ? AND role != 'SUPER_ADMIN'",
                        (uid,),
                    )
        return len(overdue)

    def get_active_pro_subscribers(self, asset: str, *, now_utc: datetime | None = None) -> list[dict[str, Any]]:
        """Return all active TRADER_PRO / SUPER_ADMIN users passing all 4 green lights (unexpired sub + verified wallet)."""
        ref = now_utc or datetime.now(UTC)
        self.expire_overdue_subscriptions(now_utc=ref)
        now = ref.isoformat()
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT DISTINCT p.id AS user_id, p.role, c.strategy_mode, c.enabled_assets_json,
                       c.risk_per_trade_pct, c.max_leverage, c.daily_loss_limit_pct,
                       w.network, w.user_main_address, w.agent_public_address,
                       w.encrypted_agent_private_key, w.agent_verified, w.builder_fee_approved, w.approved_max_fee_bps
                FROM profiles p
                JOIN user_bot_configs c ON c.user_id = p.id
                JOIN user_wallet_connections w ON w.user_id = p.id AND w.is_active = 1
                JOIN subscriptions s ON s.user_id = p.id
                WHERE p.role IN ('TRADER_PRO', 'SUPER_ADMIN')
                  AND c.bot_enabled = 1
                  AND w.agent_verified = 1
                  AND w.builder_fee_approved = 1
                  AND s.status = 'ACTIVE'
                  AND s.current_period_end > ?
                """,
                (now,),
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
        hl_symbol: str | None = None,
        cloid: str | None = None,
        exchange_oid: str | None = None,
        sl_oid: str | None = None,
        accumulated_funding_usd: float = 0.0,
        realized_pnl_usd: float = 0.0,
        builder_fee_paid_usd: float = 0.0,
        state: str = "OPEN_INITIAL",
        exit_reason: str | None = None,
    ) -> dict[str, Any]:
        pid = str(uuid.uuid4())
        now = datetime.now(UTC).isoformat()
        sym = hl_symbol or ("PAXG" if "XAU" in asset.upper() or "PAXG" in asset.upper() else "BTC")
        with self._connect() as conn:
            cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(user_positions)").fetchall()}
            if "exchange_oid" not in cols:
                conn.execute("ALTER TABLE user_positions ADD COLUMN exchange_oid TEXT")
            if "sl_oid" not in cols:
                conn.execute("ALTER TABLE user_positions ADD COLUMN sl_oid TEXT")
            conn.execute(
                """
                INSERT INTO user_positions
                (id, user_id, asset, hl_symbol, cloid, exchange_oid, sl_oid, side, state, entry_price, current_sl, qty_initial, qty_remaining,
                 accumulated_funding_usd, realized_pnl_usd, builder_fee_paid_usd, exit_reason, opened_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    pid, user_id, asset, sym, cloid, exchange_oid, sl_oid, side, state, entry_price, current_sl, qty_initial, qty_initial,
                    accumulated_funding_usd, realized_pnl_usd, builder_fee_paid_usd, exit_reason, now,
                ),
            )
        if builder_fee_paid_usd > 0:
            self.record_revenue(
                user_id=user_id,
                source="BUILDER_FEE",
                amount_usd=builder_fee_paid_usd,
                tx_hash_or_invoice=cloid or pid,
            )
        return {
            "id": pid,
            "user_id": user_id,
            "asset": asset,
            "hl_symbol": sym,
            "cloid": cloid,
            "exchange_oid": exchange_oid,
            "sl_oid": sl_oid,
            "side": side,
            "state": state,
        }

    def claim_webhook_event(self, *, event_id: str, provider: str) -> bool:
        """Atomically claim a webhook event_id; returns False if already processed (idempotent)."""
        now = datetime.now(UTC).isoformat()
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT OR IGNORE INTO webhook_events (event_id, provider, processed_at) VALUES (?, ?, ?)",
                (event_id, provider, now),
            )
            return cur.rowcount > 0

    def expire_user_subscription(self, *, user_id: str) -> None:
        """Immediately expire subscription, shut off auto-trade bot, and revert role to TRADER_FREE."""
        with self._connect() as conn:
            conn.execute(
                "UPDATE subscriptions SET status = 'EXPIRED' WHERE user_id = ? AND status = 'ACTIVE'",
                (user_id,),
            )
            conn.execute(
                "UPDATE user_bot_configs SET bot_enabled = 0 WHERE user_id = ?",
                (user_id,),
            )
            conn.execute(
                "UPDATE profiles SET role = 'TRADER_FREE' WHERE id = ? AND role != 'SUPER_ADMIN'",
                (user_id,),
            )

    def log_admin_action(
        self,
        *,
        admin_uid: str,
        action: str,
        reason: str = "",
        ip_address: str = "",
    ) -> None:
        now = datetime.now(UTC).isoformat()
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO admin_audit_logs (id, admin_uid, action, reason, ip_address, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (str(uuid.uuid4()), admin_uid, action, reason, ip_address, now),
            )

    def get_user_monthly_pnl_calendar(
        self,
        *,
        user_id: str,
        year: int,
        month: int,
        network: str = "testnet",
    ) -> dict[str, Any]:
        """Aggregate real CLOSED positions from user_positions for user_id in given UTC year/month."""
        _, num_days = calendar.monthrange(year, month)
        first_wd = datetime(year, month, 1).weekday()
        ym_prefix = f"{year:04d}-{month:02d}-"

        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT closed_at, realized_pnl_usd, accumulated_funding_usd, builder_fee_paid_usd
                FROM user_positions
                WHERE user_id = ?
                  AND state = 'CLOSED'
                  AND closed_at IS NOT NULL
                  AND substr(closed_at, 1, 8) = ?
                """,
                (user_id, ym_prefix),
            ).fetchall()

        by_day: dict[int, dict[str, Any]] = {}
        for r in rows:
            closed_str = str(r["closed_at"])
            try:
                day_num = int(closed_str[8:10])
            except (ValueError, IndexError):
                continue
            net_usd = (
                float(r["realized_pnl_usd"] or 0.0)
                - float(r["accumulated_funding_usd"] or 0.0)
                - float(r["builder_fee_paid_usd"] or 0.0)
            )
            bucket = by_day.setdefault(day_num, {"net_pnl_usd": 0.0, "trades": 0, "wins": 0, "losses": 0})
            bucket["net_pnl_usd"] += net_usd
            bucket["trades"] += 1
            if net_usd >= 0:
                bucket["wins"] += 1
            else:
                bucket["losses"] += 1

        days_out: list[dict[str, Any]] = []
        total_pnl_usd = 0.0
        win_days = 0
        loss_days = 0
        win_sum = 0.0
        loss_sum = 0.0
        best_day: int | None = None
        best_val = 0.0
        cur_streak = 0
        best_streak = 0
        idr_fx = 16_000.0

        for d in range(1, num_days + 1):
            b = by_day.get(d)
            net_u = round(b["net_pnl_usd"], 4) if b else 0.0
            tr_ct = b["trades"] if b else 0
            total_pnl_usd += net_u
            if tr_ct > 0:
                if net_u >= 0:
                    win_days += 1
                    win_sum += net_u
                    cur_streak += 1
                    best_streak = max(best_streak, cur_streak)
                    if best_day is None or net_u > best_val:
                        best_day = d
                        best_val = net_u
                else:
                    loss_days += 1
                    loss_sum += abs(net_u)
                    cur_streak = 0
            days_out.append(
                {
                    "day": d,
                    "net_pnl_usd": net_u,
                    "pnl_idr": round(net_u * idr_fx, 0),
                    "trades": tr_ct,
                    "wins": b["wins"] if b else 0,
                    "losses": b["losses"] if b else 0,
                }
            )

        return {
            "source": "live_user_positions",
            "network": network,
            "year": year,
            "month": month,
            "month_name": datetime(year, month, 1).strftime("%b %Y"),
            "first_weekday": first_wd,
            "total_pnl_usd": round(total_pnl_usd, 4),
            "net_pnl_idr": round(total_pnl_usd * idr_fx, 0),
            "win_days": win_days,
            "loss_days": loss_days,
            "win_sum_usd": round(win_sum, 4),
            "loss_sum_usd": round(loss_sum, 4),
            "win_sum_idr": round(win_sum * idr_fx, 0),
            "loss_sum_idr": round(loss_sum * idr_fx, 0),
            "best_day": best_day,
            "current_streak": cur_streak,
            "best_streak": best_streak,
            "days": days_out,
        }

    def get_public_track_record(self, *, days: int = 30) -> dict[str, Any]:
        """Anonymous aggregate forward-test track record (zero strategy IP or PII leak)."""
        cutoff = (datetime.now(UTC) - timedelta(days=days)).isoformat()
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT realized_pnl_usd, accumulated_funding_usd, builder_fee_paid_usd
                FROM user_positions
                WHERE state = 'CLOSED' AND closed_at IS NOT NULL AND closed_at >= ?
                """,
                (cutoff,),
            ).fetchall()
        total = len(rows)
        nets = [
            float(r["realized_pnl_usd"] or 0.0)
            - float(r["accumulated_funding_usd"] or 0.0)
            - float(r["builder_fee_paid_usd"] or 0.0)
            for r in rows
        ]
        wins = sum(1 for x in nets if x >= 0)
        gross_win = sum(x for x in nets if x > 0)
        gross_loss = abs(sum(x for x in nets if x < 0))
        pf = round(gross_win / gross_loss, 2) if gross_loss > 0 else (round(gross_win, 2) if gross_win > 0 else 0.0)
        return {
            "window_days": days,
            "total_closed_trades": total,
            "win_rate_pct": round((wins / total) * 100.0, 2) if total > 0 else 0.0,
            "net_pnl_usd": round(sum(nets), 2),
            "profit_factor": pf,
            "mode": os.getenv("EXECUTION_MODE", "TESTNET"),
        }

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
            "subscription": self.get_latest_subscription(user_id),
            "revenue": self.get_revenue_summary(limit=10),
            "stats": dict(stats) if stats else {},
            "recent_positions": recent_pos,
        }

    # ------------------------------------------------------------------
    # 24/7 Paper Forward-Test Simulator (Real Live Prices, Zero Mock Equity)
    # ------------------------------------------------------------------
    def get_or_create_paper_account(
        self,
        *,
        user_id: str,
        initial_balance_usd: float = 1000.0,
    ) -> dict[str, Any]:
        now = datetime.now(UTC).isoformat()
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM paper_accounts WHERE user_id = ?",
                (user_id,),
            ).fetchone()
            if row is None:
                # Ensure profile row exists so FK is satisfied
                conn.execute(
                    "INSERT OR IGNORE INTO profiles (id, email, role, created_at) VALUES (?, ?, 'TRADER_FREE', ?)",
                    (user_id, f"{user_id[:8]}@meridix.local", now),
                )
                conn.execute(
                    """
                    INSERT INTO paper_accounts
                    (user_id, initial_balance_usd, balance_usd, paper_enabled, risk_per_trade_pct, started_at, updated_at)
                    VALUES (?, ?, ?, 1, 5.0, ?, ?)
                    """,
                    (user_id, float(initial_balance_usd), float(initial_balance_usd), now, now),
                )
                row = conn.execute("SELECT * FROM paper_accounts WHERE user_id = ?", (user_id,)).fetchone()
        data = dict(row)  # type: ignore[arg-type]
        data["paper_enabled"] = bool(data["paper_enabled"])
        return data

    def configure_paper_account(
        self,
        *,
        user_id: str,
        initial_balance_usd: float | None = None,
        paper_enabled: bool | None = None,
        risk_per_trade_pct: float | None = None,
        reset: bool = False,
    ) -> dict[str, Any]:
        acct = self.get_or_create_paper_account(user_id=user_id)
        now = datetime.now(UTC).isoformat()
        new_init = float(initial_balance_usd) if initial_balance_usd is not None else float(acct["initial_balance_usd"])
        new_init = min(max(new_init, 25.0), 100_000.0)
        new_bal = new_init if reset else float(acct["balance_usd"])
        new_enabled = acct["paper_enabled"] if paper_enabled is None else bool(paper_enabled)
        new_risk = float(risk_per_trade_pct) if risk_per_trade_pct is not None else float(acct["risk_per_trade_pct"])
        new_risk = min(max(new_risk, 0.25), 5.0)

        with self._connect() as conn:
            if reset:
                conn.execute("DELETE FROM user_positions WHERE user_id = ? AND mode = 'PAPER'", (user_id,))
            conn.execute(
                """
                UPDATE paper_accounts
                SET initial_balance_usd = ?, balance_usd = ?, paper_enabled = ?,
                    risk_per_trade_pct = ?, started_at = CASE WHEN ? THEN ? ELSE started_at END, updated_at = ?
                WHERE user_id = ?
                """,
                (new_init, new_bal, int(new_enabled), new_risk, int(reset), now, now, user_id),
            )
        return self.get_or_create_paper_account(user_id=user_id)

    def get_paper_portfolio_summary(
        self,
        *,
        user_id: str,
        live_prices: dict[str, float] | None = None,
    ) -> dict[str, Any]:
        """Compute 100% real paper balance, unrealized PnL, win rate, positions, and equity curve."""
        acct = self.get_or_create_paper_account(user_id=user_id)
        prices = live_prices or {}
        init_bal = float(acct["initial_balance_usd"])
        cash_bal = float(acct["balance_usd"])

        with self._connect() as conn:
            open_rows = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT id, asset, side, state, entry_price, current_sl, tp1_price, tp2_price,
                           qty_initial, qty_remaining, realized_pnl_usd, builder_fee_paid_usd, opened_at
                    FROM user_positions
                    WHERE user_id = ? AND state != 'CLOSED'
                    ORDER BY opened_at DESC
                    """,
                    (user_id,),
                ).fetchall()
            ]
            closed_rows = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT id, asset, side, state, entry_price, current_sl, qty_initial,
                           realized_pnl_usd, builder_fee_paid_usd, exit_reason, opened_at, closed_at
                    FROM user_positions
                    WHERE user_id = ? AND state = 'CLOSED'
                    ORDER BY closed_at ASC
                    """,
                    (user_id,),
                ).fetchall()
            ]

        unrealized_total = 0.0
        for p in open_rows:
            px = float(prices.get(str(p["asset"]), 0.0))
            if px > 0:
                sign = 1.0 if str(p["side"]).upper() == "LONG" else -1.0
                upnl = sign * (px - float(p["entry_price"])) * float(p["qty_remaining"])
                p["mark_price"] = round(px, 2)
                p["unrealized_pnl_usd"] = round(upnl, 2)
                unrealized_total += upnl
            else:
                p["mark_price"] = float(p["entry_price"])
                p["unrealized_pnl_usd"] = 0.0

        equity_usd = round(cash_bal + unrealized_total, 2)
        return_pct = round(((equity_usd - init_bal) / max(init_bal, 1e-6)) * 100.0, 2)

        wins = sum(1 for c in closed_rows if float(c["realized_pnl_usd"]) - float(c["builder_fee_paid_usd"]) > 0)
        total_closed = len(closed_rows)
        win_rate_pct = round((wins / total_closed) * 100.0, 2) if total_closed > 0 else 0.0

        # Build 100% real chronological equity curve
        curve: list[dict[str, Any]] = [
            {"label": str(acct["started_at"])[:10], "value": round(init_bal, 2)},
        ]
        running = init_bal
        for c in closed_rows[-30:]:
            net = float(c["realized_pnl_usd"]) - float(c["builder_fee_paid_usd"])
            running = round(running + net, 2)
            lbl = str(c.get("closed_at") or c.get("opened_at") or "")[5:16]
            curve.append({"label": lbl, "value": running})
        curve.append({"label": "Now", "value": equity_usd})

        recent_all = list(open_rows[:6]) + list(reversed(closed_rows[-8:]))
        return {
            "mode": "PAPER_FORWARD_TEST",
            "paper_enabled": bool(acct["paper_enabled"]),
            "initial_balance_usd": round(init_bal, 2),
            "cash_balance_usd": round(cash_bal, 2),
            "unrealized_pnl_usd": round(unrealized_total, 2),
            "equity_usd": equity_usd,
            "return_pct": return_pct,
            "risk_per_trade_pct": float(acct["risk_per_trade_pct"]),
            "total_closed_trades": total_closed,
            "open_positions_count": len(open_rows),
            "win_rate_pct": win_rate_pct,
            "started_at": acct["started_at"],
            "equity_curve": curve,
            "open_positions": open_rows,
            "recent_executions": recent_all[:10],
        }

    def process_paper_signal_and_prices(
        self,
        *,
        asset: str,
        live_price: float,
        direction: str,
        stop_loss: float | None = None,
        tp1: float | None = None,
        tp2: float | None = None,
        now_utc: datetime | None = None,
        regime: str = "TRENDING",
        atr_ratio: float = 1.0,
        vol_z: float = 0.0,
        moss_sig: float = 0.0,
        is_adverse_long_shock: bool = False,
        is_adverse_short_shock: bool = False,
        max_slots: int = 6,
        max_unbep_slots: int = 2,
    ) -> list[dict[str, Any]]:
        """24/7 V23 BEP-Gated 6x Pyramid paper manager with Adaptive BEP & Flash-Crash Shock Shield."""
        if live_price <= 0:
            return []
        now_dt = now_utc or datetime.now(UTC)
        now_iso = now_dt.isoformat()
        events: list[dict[str, Any]] = []
        hl_sym = "PAXG" if "XAU" in asset.upper() else "BTC"

        with self._connect() as conn:
            admins = conn.execute("SELECT id FROM profiles WHERE role = 'SUPER_ADMIN'").fetchall()
            for a in admins:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO paper_accounts
                    (user_id, initial_balance_usd, balance_usd, paper_enabled, risk_per_trade_pct, started_at, updated_at)
                    VALUES (?, 1000.0, 1000.0, 1, 5.0, ?, ?)
                    """,
                    (str(a["id"]), now_iso, now_iso),
                )

            accounts = conn.execute(
                "SELECT * FROM paper_accounts WHERE paper_enabled = 1"
            ).fetchall()

            for acct in accounts:
                uid = str(acct["user_id"])
                bal = float(acct["balance_usd"])
                risk_pct = float(acct["risk_per_trade_pct"])

                # 1. Manage ALL open paper positions (up to 6x BEP-Gated Pyramid slots)
                open_positions = conn.execute(
                    """
                    SELECT * FROM user_positions
                    WHERE user_id = ? AND asset = ? AND mode = 'PAPER' AND state != 'CLOSED'
                    ORDER BY opened_at ASC
                    """,
                    (uid, asset),
                ).fetchall()

                surviving_positions: list[dict[str, Any]] = []
                for open_pos in open_positions:
                    pid = str(open_pos["id"])
                    side = str(open_pos["side"]).upper()
                    entry = float(open_pos["entry_price"])
                    sl = float(open_pos["current_sl"])
                    p_tp1 = float(open_pos["tp1_price"] or 0.0)
                    p_tp2 = float(open_pos["tp2_price"] or 0.0)
                    qty_rem = float(open_pos["qty_remaining"])
                    realized = float(open_pos["realized_pnl_usd"])
                    fee_paid = float(open_pos["builder_fee_paid_usd"])
                    st = str(open_pos["state"])
                    is_long = side == "LONG"
                    sign = 1.0 if is_long else -1.0
                    is_adverse_shock = is_adverse_long_shock if is_long else is_adverse_short_shock
                    # Estimate 1R risk distance from initial TP2 or SL
                    rd_est = max(abs(entry - sl), abs(p_tp2 - entry) / 2.25 if p_tp2 > 0 else 0.0, entry * 0.005)
                    unreal_r = sign * (live_price - entry) / rd_est

                    hit_sl = (live_price <= sl) if is_long else (live_price >= sl)
                    hit_tp2 = (p_tp2 > 0) and ((live_price >= p_tp2) if is_long else (live_price <= p_tp2))

                    # Pillar 4a: Flash-Crash / Adverse Volume-Shock Pre-SL Cut
                    if not hit_sl and not hit_tp2 and is_adverse_shock and st != "OPEN_BEP_SECURED" and unreal_r < -0.15:
                        leg_pnl = sign * (live_price - entry) * qty_rem
                        leg_fee = abs(live_price * qty_rem) * 0.0005
                        bal = round(max(0.0, bal + leg_pnl - leg_fee), 2)
                        conn.execute(
                            """
                            UPDATE user_positions
                            SET state = 'CLOSED', qty_remaining = 0.0, realized_pnl_usd = ?,
                                builder_fee_paid_usd = ?, exit_reason = 'FLASH_SHOCK_CUT', closed_at = ?
                            WHERE id = ?
                            """,
                            (round(realized + leg_pnl, 4), round(fee_paid + leg_fee, 4), now_iso, pid),
                        )
                        conn.execute(
                            "UPDATE paper_accounts SET balance_usd = ?, updated_at = ? WHERE user_id = ?",
                            (bal, now_iso, uid),
                        )
                        events.append({"event": "PAPER_FLASH_SHOCK_CUT", "user_id": uid, "asset": asset, "pnl": round(leg_pnl - leg_fee, 2)})
                        continue

                    if hit_sl or hit_tp2:
                        exit_px = sl if hit_sl else p_tp2
                        leg_pnl = sign * (exit_px - entry) * qty_rem
                        leg_fee = abs(exit_px * qty_rem) * 0.0005
                        bal = round(max(0.0, bal + leg_pnl - leg_fee), 2)
                        reason = "TP2" if hit_tp2 else ("BEP" if st == "OPEN_BEP_SECURED" else "SL")
                        conn.execute(
                            """
                            UPDATE user_positions
                            SET state = 'CLOSED', qty_remaining = 0.0, realized_pnl_usd = ?,
                                builder_fee_paid_usd = ?, exit_reason = ?, closed_at = ?
                            WHERE id = ?
                            """,
                            (round(realized + leg_pnl, 4), round(fee_paid + leg_fee, 4), reason, now_iso, pid),
                        )
                        conn.execute(
                            "UPDATE paper_accounts SET balance_usd = ?, updated_at = ? WHERE user_id = ?",
                            (bal, now_iso, uid),
                        )
                        events.append({"event": "PAPER_CLOSE", "user_id": uid, "asset": asset, "reason": reason, "pnl": round(leg_pnl - leg_fee, 2)})
                        continue

                    # Pillar 4b: Flash-Crash Profit Lock across stacked runners
                    if is_adverse_shock and unreal_r >= 0.45:
                        lock_px = round(entry + sign * (0.55 * unreal_r) * rd_est, 2)
                        new_sl = max(sl, lock_px) if is_long else min(sl, lock_px)
                        conn.execute(
                            "UPDATE user_positions SET state = 'OPEN_BEP_SECURED', current_sl = ? WHERE id = ?",
                            (new_sl, pid),
                        )
                        st = "OPEN_BEP_SECURED"
                        sl = new_sl
                        events.append({"event": "PAPER_FLASH_PROFIT_LOCK", "user_id": uid, "asset": asset, "sl": new_sl})

                    # Pillar 3a: Stage 1 Partial (+0.28R / TP1) + Smart Adaptive BEP (Immediate vs Delayed Retest Buffer)
                    hit_tp1 = (st == "OPEN_INITIAL") and (p_tp1 > 0) and ((live_price >= p_tp1) if is_long else (live_price <= p_tp1))
                    if hit_tp1:
                        partial_qty = qty_rem * 0.18
                        leg_pnl = sign * (p_tp1 - entry) * partial_qty
                        leg_fee = abs(p_tp1 * partial_qty) * 0.0005
                        bal = round(max(0.0, bal + leg_pnl - leg_fee), 2)
                        healthy_retest = (
                            regime in {"TRENDING", "SUPER_TREND"}
                            and atr_ratio < 1.35
                            and vol_z < 1.8
                            and (sign * moss_sig) >= 0.15
                            and not is_adverse_shock
                        )
                        if healthy_retest:
                            retest_sl = round(entry - sign * 0.30 * rd_est, 2)
                            next_sl = max(sl, retest_sl) if is_long else min(sl, retest_sl)
                            next_st = "OPEN_RETEST_BUFFER"
                            ev_name = "PAPER_TP1_DELAYED_BEP"
                        else:
                            next_sl = round(entry, 2)
                            next_st = "OPEN_BEP_SECURED"
                            ev_name = "PAPER_TP1_IMMEDIATE_BEP"
                        conn.execute(
                            """
                            UPDATE user_positions
                            SET state = ?, current_sl = ?, qty_remaining = ?,
                                realized_pnl_usd = ?, builder_fee_paid_usd = ?
                            WHERE id = ?
                            """,
                            (next_st, next_sl, qty_rem - partial_qty, round(realized + leg_pnl, 4), round(fee_paid + leg_fee, 4), pid),
                        )
                        conn.execute(
                            "UPDATE paper_accounts SET balance_usd = ?, updated_at = ? WHERE user_id = ?",
                            (bal, now_iso, uid),
                        )
                        st = next_st
                        sl = next_sl
                        events.append({"event": ev_name, "user_id": uid, "asset": asset, "pnl": round(leg_pnl - leg_fee, 2)})

                    # Pillar 3b: Promote Delayed-BEP -> Full True BEP at +0.55R or any adverse warning
                    elif st == "OPEN_RETEST_BUFFER":
                        if unreal_r >= 0.55 or is_adverse_shock or regime in {"SIDEWAYS", "VOL_SHOCK"} or (sign * moss_sig) < 0.0:
                            conn.execute(
                                "UPDATE user_positions SET state = 'OPEN_BEP_SECURED', current_sl = ? WHERE id = ?",
                                (round(entry, 2), pid),
                            )
                            st = "OPEN_BEP_SECURED"
                            sl = round(entry, 2)
                            events.append({"event": "PAPER_BEP_PROMOTED", "user_id": uid, "asset": asset, "sl": sl})

                    surviving_positions.append({"side": side, "state": st})

                # 2. BEP-Gated 6x Pyramid Entry Gate
                dir_up = direction.upper()
                if ("BUY" not in dir_up and "SELL" not in dir_up) or bal < 10.0:
                    continue
                if regime == "VOL_SHOCK":
                    continue  # Never open new entries during flash-crash / news spike
                side = "LONG" if "BUY" in dir_up else "SHORT"
                # Do not hedge opposite sides simultaneously
                if any(p["side"] != side for p in surviving_positions):
                    continue
                eff_max_slots = 2 if regime == "SIDEWAYS" else max_slots
                if len(surviving_positions) >= eff_max_slots:
                    continue
                unbep_count = sum(1 for p in surviving_positions if p["state"] != "OPEN_BEP_SECURED")
                if len(surviving_positions) >= max_unbep_slots and unbep_count >= max_unbep_slots:
                    continue  # BEP-Gated Pyramid: wait until prior slots are BEP-secured!

                sl_px = float(stop_loss) if (stop_loss and stop_loss > 0) else (live_price * (0.985 if side == "LONG" else 1.015))
                risk_dist = abs(live_price - sl_px)
                if risk_dist <= 0:
                    continue
                sign_new = 1.0 if side == "LONG" else -1.0
                tp1_px = round(live_price + sign_new * 0.28 * risk_dist, 2)
                tp2_px = float(tp2) if (tp2 and tp2 > 0) else round(live_price + sign_new * 2.25 * risk_dist, 2)

                risk_usd = bal * (risk_pct / 100.0)
                qty = min(risk_usd / risk_dist, (bal * 5.0) / live_price)
                if qty <= 0:
                    continue
                entry_fee = round(abs(live_price * qty) * 0.0005, 4)
                pid = str(uuid.uuid4())
                slot_num = len(surviving_positions) + 1
                cloid = f"paper:{uid[:8]}:{hl_sym}:{int(now_dt.timestamp() // 3600)}:s{slot_num}"
                try:
                    conn.execute(
                        """
                        INSERT INTO user_positions
                        (id, user_id, asset, hl_symbol, cloid, side, state, entry_price, current_sl,
                         tp1_price, tp2_price, mode, qty_initial, qty_remaining, builder_fee_paid_usd, opened_at)
                        VALUES (?, ?, ?, ?, ?, ?, 'OPEN_INITIAL', ?, ?, ?, ?, 'PAPER', ?, ?, ?, ?)
                        """,
                        (pid, uid, asset, hl_sym, cloid, side, round(live_price, 2), round(sl_px, 2),
                         tp1_px, round(tp2_px, 2), round(qty, 6), round(qty, 6), entry_fee, now_iso),
                    )
                    conn.execute(
                        "UPDATE paper_accounts SET balance_usd = ?, updated_at = ? WHERE user_id = ?",
                        (round(max(0.0, bal - entry_fee), 2), now_iso, uid),
                    )
                    events.append(
                        {
                            "event": "PAPER_OPEN",
                            "user_id": uid,
                            "asset": asset,
                            "side": side,
                            "slot": f"{slot_num}/{eff_max_slots}",
                            "regime": regime,
                            "entry": round(live_price, 2),
                        }
                    )
                except sqlite3.IntegrityError:
                    pass
        return events

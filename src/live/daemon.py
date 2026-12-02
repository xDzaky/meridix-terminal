"""24/7 Single-Engine Coordinator, Reconciliation Watchdog & Telegram Control (`src/live/daemon.py`).

Implements PRD v4 Section 4:
- Zero code divergence: Backtest, Paper/Demo, and 24/7 Live Daemon all execute `SingleEngineCoordinator.process_closed_bar()`.
- Persistent state transitions (`OPEN_INITIAL -> BEP_ARMED -> TP2_FILLED -> RUNNER_TRAILING -> CLOSED`)
  with idempotent `client_order_id` surviving `SIGKILL` restarts.
- Startup & 60s Broker Reconciliation Loop (recovers offline fills, installs emergency SL on unprotected positions).
- Telegram command handlers: `/status`, `/pause`, `/flatten_all`.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from src.core.engine_interface import EntryOrder, ExecutionAdapter
from src.core.schemas import AssetSymbol, CapitalConfig, OHLCVBar
from src.execution.capital_sizer import CapitalSizer
from src.execution.position_manager import compute_true_bep
from src.live.adapters import SimulatedBrokerAdapter
from src.live.state_store import LivePositionRecord, LiveStateStore
from src.strategies.base import BaseStrategy, StrategySignal


class SingleEngineCoordinator:
    """Unified execution kernel guaranteeing 100% parity between Backtest, Paper, and 24/7 Live."""

    def __init__(
        self,
        strategy: BaseStrategy,
        adapter: ExecutionAdapter,
        state_store: LiveStateStore,
        capital_config: CapitalConfig | None = None,
        record_parity: bool = True,
    ) -> None:
        self.strategy = strategy
        self.adapter = adapter
        self.store = state_store
        self.sizer = CapitalSizer(capital_config or CapitalConfig(allow_micro_lot_override=True))
        self.record_parity = record_parity
        self.paused: bool = False
        self._bar_buffer: list[OHLCVBar] = []

    def load_warmup_bars(self, historical_bars: list[OHLCVBar]) -> None:
        """Load identical 300-bar canonical warmup buffer before processing live bars."""
        self._bar_buffer = [b for b in historical_bars if b.is_closed][-300:]

    async def reconcile_with_broker(self) -> list[str]:
        """Reconcile local persistent DB with broker/exchange snapshot (startup & every 60s)."""
        asset = self.strategy.asset.value
        actions: list[str] = []
        snap = await self.adapter.get_open_positions_and_orders(asset)
        local_pos = self.store.get_open_position(asset)
        broker_pos = snap.positions[0] if snap.positions else None

        # Case 1: Broker closed position while daemon was offline -> close local DB record
        if local_pos is not None and broker_pos is None:
            local_pos.state = "CLOSED"
            local_pos.remaining_qty = 0.0
            local_pos.exit_reason = local_pos.exit_reason or "RECONCILED_OFFLINE_CLOSE"
            local_pos.closed_utc = datetime.now(UTC).isoformat()
            self.store.save_position(local_pos)
            actions.append(f"RECONCILED_CLOSED:{local_pos.position_id}")
            return actions

        # Case 2: Both open -> verify TP1 fill / BEP_ARMED state and ensure hard SL exists
        if local_pos is not None and broker_pos is not None:
            filled_kinds = {o.kind for o in snap.filled_orders if o.position_id == local_pos.position_id}
            if "TP1" in filled_kinds and local_pos.state == "OPEN_INITIAL":
                local_pos.state = "BEP_ARMED"
                local_pos.remaining_qty = broker_pos.qty
                bep_cid = f"{local_pos.position_id}-sl-bep"
                if not self.store.has_client_order(bep_cid):
                    new_sl_id = await self.adapter.amend_stop_loss(
                        local_pos.sl_order_id or "",
                        local_pos.bep_price,
                        broker_pos.qty,
                        bep_cid,
                    )
                    self.store.record_order(
                        bep_cid, new_sl_id, local_pos.position_id, asset, "SL_BEP", local_pos.bep_price, broker_pos.qty
                    )
                    local_pos.sl_order_id = new_sl_id
                local_pos.current_sl = local_pos.bep_price
                self.store.save_position(local_pos)
                actions.append(f"RECONCILED_BEP_ARMED:{local_pos.position_id}")

            # Verify hard SL order is present on broker; if missing, place emergency SL
            has_open_sl = any(o.kind == "SL" and o.status == "OPEN" for o in snap.open_orders)
            if not has_open_sl:
                em_cid = f"{local_pos.position_id}-sl-emergency"
                if not self.store.has_client_order(em_cid):
                    em_id = await self.adapter.place_hard_stop_loss(
                        local_pos.position_id,
                        asset,
                        local_pos.side,
                        local_pos.current_sl,
                        broker_pos.qty,
                        em_cid,
                    )
                    self.store.record_order(
                        em_cid, em_id, local_pos.position_id, asset, "SL_EMERGENCY", local_pos.current_sl, broker_pos.qty
                    )
                    local_pos.sl_order_id = em_id
                    self.store.save_position(local_pos)
                    actions.append(f"EMERGENCY_SL_INSTALLED:{local_pos.position_id}")
        return actions

    async def process_closed_bar(self, bar: OHLCVBar, macro_score: float = 0.0) -> StrategySignal:
        """Process exactly one closed bar identically in Backtest, Paper, and 24/7 Live."""
        if not bar.is_closed:
            return self.strategy.on_bar_close(self._bar_buffer + [bar], macro_score=macro_score)

        self._bar_buffer.append(bar)
        if len(self._bar_buffer) > 320:
            self._bar_buffer = self._bar_buffer[-320:]

        asset = self.strategy.asset.value
        event_note: str | None = None

        # 1. Process exchange/simulated fills on this closed bar first
        if isinstance(self.adapter, SimulatedBrokerAdapter):
            fills = self.adapter.process_bar_fills(bar)
            local_pos = self.store.get_open_position(asset)
            if local_pos is not None and fills:
                direction = 1.0 if local_pos.side == "LONG" else -1.0
                for order, fill_px, fee in fills:
                    qty = min(local_pos.remaining_qty, order.qty)
                    gross = direction * (fill_px - local_pos.entry_price) * qty
                    local_pos.realized_pnl_usd += gross - fee
                    local_pos.fees_usd += fee
                    local_pos.remaining_qty = max(0.0, local_pos.remaining_qty - qty)

                    if order.kind == "SL":
                        local_pos.state = "CLOSED"
                        local_pos.remaining_qty = 0.0
                        local_pos.exit_reason = "TRAILING_STOP" if local_pos.state == "RUNNER_TRAILING" else ("BEP" if local_pos.current_sl == local_pos.bep_price else "SL")
                        local_pos.closed_utc = bar.timestamp_utc.isoformat()
                        self.sizer.record_trade_closed(local_pos.realized_pnl_usd, bar.timestamp_utc)
                        event_note = f"CLOSED_{local_pos.exit_reason}"
                    elif order.kind == "TP1" and local_pos.remaining_qty > 1e-9:
                        local_pos.state = "BEP_ARMED"
                        local_pos.current_sl = local_pos.bep_price
                        bep_cid = f"{local_pos.position_id}-sl-bep"
                        if not self.store.has_client_order(bep_cid):
                            new_sl_id = await self.adapter.amend_stop_loss(
                                local_pos.sl_order_id or "",
                                local_pos.bep_price,
                                local_pos.remaining_qty,
                                bep_cid,
                            )
                            self.store.record_order(
                                bep_cid, new_sl_id, local_pos.position_id, asset, "SL_BEP", local_pos.bep_price, local_pos.remaining_qty
                            )
                            local_pos.sl_order_id = new_sl_id
                        event_note = "TP1_FILLED->BEP_ARMED"
                    elif order.kind == "TP2":
                        if local_pos.remaining_qty <= 1e-9:
                            local_pos.state = "CLOSED"
                            local_pos.exit_reason = "TP1_TP2"
                            local_pos.closed_utc = bar.timestamp_utc.isoformat()
                            self.sizer.record_trade_closed(local_pos.realized_pnl_usd, bar.timestamp_utc)
                            event_note = "TP2_CLOSED"
                        else:
                            local_pos.state = "RUNNER_TRAILING"
                            lock_r = 1.0 if self.strategy.asset == AssetSymbol.XAUUSD else 1.2
                            lock_sl = round(local_pos.entry_price + direction * lock_r * local_pos.risk_dist, 2)
                            is_better = (lock_sl > local_pos.current_sl) if direction > 0 else (lock_sl < local_pos.current_sl)
                            if is_better:
                                local_pos.current_sl = lock_sl
                                cid = f"{local_pos.position_id}-sl-tp2"
                                if not self.store.has_client_order(cid):
                                    new_sl_id = await self.adapter.amend_stop_loss(
                                        local_pos.sl_order_id or "",
                                        lock_sl,
                                        local_pos.remaining_qty,
                                        cid,
                                    )
                                    self.store.record_order(
                                        cid, new_sl_id, local_pos.position_id, asset, "SL_TP2", lock_sl, local_pos.remaining_qty
                                    )
                                    local_pos.sl_order_id = new_sl_id
                            event_note = "TP2_FILLED->RUNNER_TRAILING"
                self.store.save_position(local_pos)

        # 2. Evaluate strategy kernel on closed bar
        sig = self.strategy.on_bar_close(self._bar_buffer, macro_score=macro_score)
        local_pos = self.store.get_open_position(asset)

        # 3. Manage Runner Trailing Stop & XAU 20:45 UTC auto-flatten
        if local_pos is not None:
            if (
                sig.force_flatten_utc_hour is not None
                and bar.timestamp_utc.hour == sig.force_flatten_utc_hour
                and bar.timestamp_utc.minute >= 45
            ):
                pnl = await self.adapter.flatten_position(asset, bar.close)
                local_pos.realized_pnl_usd += pnl
                local_pos.remaining_qty = 0.0
                local_pos.state = "CLOSED"
                local_pos.exit_reason = "ROLLOVER_FLATTEN"
                local_pos.closed_utc = bar.timestamp_utc.isoformat()
                self.store.save_position(local_pos)
                self.sizer.record_trade_closed(local_pos.realized_pnl_usd, bar.timestamp_utc)
                event_note = "ROLLOVER_FLATTEN"
                local_pos = None
            elif local_pos.state == "RUNNER_TRAILING" and sig.trailing_level is not None:
                is_long = local_pos.side == "LONG"
                cand = sig.trailing_level
                valid = (cand < bar.close and cand > local_pos.current_sl) if is_long else (cand > bar.close and cand < local_pos.current_sl)
                if valid:
                    local_pos.current_sl = round(cand, 2)
                    cid = f"{local_pos.position_id}-trail-{int(bar.timestamp_utc.timestamp())}"
                    new_sl_id = await self.adapter.amend_stop_loss(
                        local_pos.sl_order_id or "",
                        local_pos.current_sl,
                        local_pos.remaining_qty,
                        cid,
                    )
                    self.store.record_order(
                        cid, new_sl_id, local_pos.position_id, asset, "SL_TRAIL", local_pos.current_sl, local_pos.remaining_qty
                    )
                    local_pos.sl_order_id = new_sl_id
                    self.store.save_position(local_pos)
                    event_note = f"TRAIL_SL->{local_pos.current_sl}"

        # 4. Open new position if flat, not paused, and strategy emitted LONG/SHORT
        if local_pos is None and not self.paused and sig.action in ("LONG", "SHORT"):
            sizing = self.sizer.size_position(
                asset=self.strategy.asset,
                entry_price=sig.entry_price,
                stop_loss=sig.stop_loss,
                timestamp_utc=bar.timestamp_utc,
                regime_risk_multiplier=sig.risk_multiplier,
            )
            if sizing.allowed and sizing.units > 0.0:
                self.sizer.record_trade_opened(bar.timestamp_utc)
                entry_cid = f"entry-{asset.replace('/', '')}-{int(bar.timestamp_utc.timestamp())}"
                fill = await self.adapter.place_market_or_limit_entry(
                    EntryOrder(
                        client_order_id=entry_cid,
                        asset=asset,
                        side=sig.action,
                        qty=sizing.units,
                        reference_price=sig.entry_price,
                    )
                )
                if fill.filled:
                    pos_id = f"pos-{fill.order_id}"
                    sp_bps = 3.0 if self.strategy.asset == AssetSymbol.XAUUSD else 1.0
                    fee_r = 0.00005 if self.strategy.asset == AssetSymbol.XAUUSD else 0.0004
                    bep_px = compute_true_bep(fill.fill_price, sig.action, sig.atr_14, sp_bps, fee_r)
                    risk_dist = max(abs(fill.fill_price - sig.stop_loss), sig.atr_14 * 0.5)

                    sl_cid = f"{pos_id}-sl-init"
                    tp1_cid = f"{pos_id}-tp1"
                    tp2_cid = f"{pos_id}-tp2"
                    tp1_qty = round(fill.filled_qty * sig.tp1_pct, 6)
                    tp2_qty = round(fill.filled_qty * sig.tp2_pct, 6)

                    sl_id = await self.adapter.place_hard_stop_loss(pos_id, asset, sig.action, sig.stop_loss, fill.filled_qty, sl_cid)
                    tp1_id = await self.adapter.place_reduce_only_tp(pos_id, asset, sig.action, "TP1", sig.tp1_price, tp1_qty, tp1_cid)
                    tp2_id = await self.adapter.place_reduce_only_tp(pos_id, asset, sig.action, "TP2", sig.tp2_price, tp2_qty, tp2_cid)

                    self.store.record_order(entry_cid, fill.order_id, pos_id, asset, "ENTRY", fill.fill_price, fill.filled_qty, "FILLED")
                    self.store.record_order(sl_cid, sl_id, pos_id, asset, "SL_INIT", sig.stop_loss, fill.filled_qty)
                    self.store.record_order(tp1_cid, tp1_id, pos_id, asset, "TP1", sig.tp1_price, tp1_qty)
                    self.store.record_order(tp2_cid, tp2_id, pos_id, asset, "TP2", sig.tp2_price, tp2_qty)

                    new_pos = LivePositionRecord(
                        position_id=pos_id,
                        asset=asset,
                        side=sig.action,
                        setup_name=sig.setup_name,
                        state="OPEN_INITIAL",
                        entry_price=fill.fill_price,
                        initial_sl=sig.stop_loss,
                        current_sl=sig.stop_loss,
                        bep_price=bep_px,
                        tp1_price=sig.tp1_price,
                        tp2_price=sig.tp2_price,
                        initial_qty=fill.filled_qty,
                        remaining_qty=fill.filled_qty,
                        risk_dist=risk_dist,
                        sl_order_id=sl_id,
                        tp1_order_id=tp1_id,
                        tp2_order_id=tp2_id,
                        realized_pnl_usd=-fill.fee_usd,
                        fees_usd=fill.fee_usd,
                        trailing_mode=sig.trailing_mode,
                        opened_utc=bar.timestamp_utc.isoformat(),
                    )
                    self.store.save_position(new_pos)
                    local_pos = new_pos
                    event_note = f"OPENED_{sig.action}_{sig.setup_name}"

        if self.record_parity:
            self.store.append_parity_log(
                timestamp_utc=bar.timestamp_utc,
                asset=asset,
                bar_dict=bar.model_dump(mode="json"),
                macro_score=macro_score,
                signal_action=sig.action,
                setup_name=sig.setup_name,
                score=sig.score,
                position_state=local_pos.state if local_pos else "FLAT",
                event_note=event_note,
            )

        return sig

    async def handle_telegram_command(self, command: str, latest_price: float = 0.0) -> dict[str, Any]:
        """Handle Telegram control commands: `/status`, `/pause`, `/resume`, `/flatten_all`."""
        cmd = command.strip().lower()
        asset = self.strategy.asset.value
        pos = self.store.get_open_position(asset)
        if cmd == "/pause":
            self.paused = True
            return {"command": "/pause", "paused": True, "open_position": pos.state if pos else "FLAT"}
        if cmd == "/resume":
            self.paused = False
            return {"command": "/resume", "paused": False}
        if cmd == "/flatten_all":
            self.paused = True
            pnl = await self.adapter.flatten_position(asset, latest_price or (pos.entry_price if pos else 0.0))
            if pos is not None:
                pos.realized_pnl_usd += pnl
                pos.remaining_qty = 0.0
                pos.state = "CLOSED"
                pos.exit_reason = "TELEGRAM_FLATTEN"
                pos.closed_utc = datetime.now(UTC).isoformat()
                self.store.save_position(pos)
            return {"command": "/flatten_all", "flattened": pos is not None, "realized_pnl_usd": round(pnl, 2)}
        return {
            "command": "/status",
            "asset": asset,
            "paused": self.paused,
            "equity_idr": round(self.sizer.current_equity_idr, 0),
            "equity_usd": round(self.sizer.current_equity_usd, 2),
            "drawdown_pct": round(self.sizer.current_drawdown_pct, 2),
            "open_position": pos.state if pos else "FLAT",
            "current_sl": pos.current_sl if pos else None,
        }

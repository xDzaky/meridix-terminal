"""Async Background Worker for Fast 15s V23 Shield Monitoring & Real-Time Signal Publishing."""

from __future__ import annotations

import asyncio
import logging

import numpy as np

from src.api.engine_service import SignalIntelligenceService
from src.core.schemas import AssetSymbol
from src.meridix.platform_store import MeridixPlatformStore
from src.quant.chart_annotations import generate_causal_chart_annotations
from src.quant.cycle_alpha_v22 import compute_moss_five_pillar_signal
from src.quant.indicators import atr
from src.quant.v23_adaptive_pyramid import classify_live_v23_state

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
# Prevent httpx/httpcore from logging query-string API keys in plaintext
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)
logger = logging.getLogger("rt_market.worker")


async def run_worker_loop(interval_seconds: int = 15, max_cycles: int | None = None) -> None:
    """Fast 15-second worker loop:
    - Refreshes live market data & signals every 15s for instant candle-close confirmation
      and rapid Flash-Crash / Volume-Shock / Adaptive-BEP protection.
    - Runs V23 BEP-Gated 6x Pyramid (max_slots=6, max_unbep_slots=2) on 24/7 Paper Simulator.
    """
    service = SignalIntelligenceService()
    await service.startup()
    logger.info(
        "V23 Fast Signal Worker started (interval=%ds, bus=%s, store=%s)",
        interval_seconds,
        service.bus.backend_mode,
        service.store.backend_mode,
    )
    p_store = MeridixPlatformStore()
    cycles = 0
    try:
        while True:
            if cycles > 0:
                await service.bootstrap_market_data()
                signals = await service.evaluate_all_assets(timeframe="1H")
            else:
                signals = {}
                for sym in (AssetSymbol.XAUUSD, AssetSymbol.BTCUSDT):
                    latest = await service.store.get_latest_signal(sym)
                    if latest is not None:
                        signals[sym] = latest

            for asset, sig in signals.items():
                ref_px = float(sig.risk_plan.entry_price) if (sig.risk_plan and sig.risk_plan.entry_price > 0) else 0.0
                if sig.blackout_active or ref_px <= 0:
                    continue

                eff_dir = sig.direction.value
                eff_sl = sig.risk_plan.stop_loss if sig.risk_plan else None
                eff_tp1 = sig.risk_plan.take_profit_1 if sig.risk_plan else None
                eff_tp2 = sig.risk_plan.take_profit_2 if sig.risk_plan else None

                # Evaluate live V23 Regime, Volume Shock, Moss 5-Pillar, and 1H SMC LIVE setup
                regime_name = "TRENDING"
                atr_ratio = 1.0
                vol_z = 0.0
                cur_moss = 0.0
                adv_long_shock = False
                adv_short_shock = False

                try:
                    bars_1h = await service.store.get_bars(asset, "1H", limit=240)
                    if len(bars_1h) >= 35:
                        times_u = [int(b.timestamp_utc.timestamp()) for b in bars_1h]
                        o_list = [float(b.open) for b in bars_1h]
                        h_list = [float(b.high) for b in bars_1h]
                        l_list = [float(b.low) for b in bars_1h]
                        c_list = [float(b.close) for b in bars_1h]
                        v_list = [float(b.volume) for b in bars_1h]

                        v23_state = classify_live_v23_state(o_list, h_list, l_list, c_list, v_list)
                        regime_name = v23_state.regime
                        atr_ratio = v23_state.atr_ratio
                        vol_z = v23_state.vol_z
                        adv_long_shock = v23_state.is_adverse_long_shock
                        adv_short_shock = v23_state.is_adverse_short_shock

                        o_arr = np.asarray(o_list, dtype=np.float64)
                        h_arr = np.asarray(h_list, dtype=np.float64)
                        l_arr = np.asarray(l_list, dtype=np.float64)
                        c_arr = np.asarray(c_list, dtype=np.float64)
                        v_arr = np.asarray(v_list, dtype=np.float64)
                        a_arr = atr(h_arr, l_arr, c_arr, 14)
                        moss_arr = compute_moss_five_pillar_signal(o_arr, h_arr, l_arr, c_arr, v_arr, a_arr)
                        cur_moss = float(moss_arr[-1])

                        # Sync with 1H SMC/ICT Auto-Draw LIVE setup when aligned with HTF Bias
                        if "BUY" not in eff_dir.upper() and "SELL" not in eff_dir.upper():
                            ann = generate_causal_chart_annotations(times_u, o_list, h_list, l_list, c_list, v_list)
                            live_setups = [p for p in ann.get("positions", []) if p.get("status") == "LIVE"]
                            if live_setups:
                                latest_live = live_setups[-1]
                                l_side = str(latest_live.get("side") or "").upper()
                                if l_side == "SHORT" and sig.htf_bias <= -0.25:
                                    eff_dir = "SELL"
                                    eff_sl = float(latest_live["sl"])
                                    eff_tp2 = float(latest_live["tp"])
                                    eff_tp1 = round(ref_px - 0.28 * abs(eff_sl - ref_px), 2)
                                elif l_side == "LONG" and sig.htf_bias >= 0.25:
                                    eff_dir = "BUY"
                                    eff_sl = float(latest_live["sl"])
                                    eff_tp2 = float(latest_live["tp"])
                                    eff_tp1 = round(ref_px + 0.28 * abs(ref_px - eff_sl), 2)
                except Exception as exc:
                    logger.warning("V23 telemetry eval warning for %s: %s", asset.value, exc)

                if cycles % 4 == 0:
                    logger.info(
                        "Published %s -> %s (score=%+.2f, regime=%s, ATRx=%.2f, VolZ=%+.1f, Moss=%+.2f)",
                        asset.value,
                        eff_dir,
                        sig.composite_score,
                        regime_name,
                        atr_ratio,
                        vol_z,
                        cur_moss,
                    )

                paper_events = p_store.process_paper_signal_and_prices(
                    asset=asset.value,
                    live_price=ref_px,
                    direction=eff_dir,
                    stop_loss=eff_sl,
                    tp1=eff_tp1,
                    tp2=eff_tp2,
                    regime=regime_name,
                    atr_ratio=atr_ratio,
                    vol_z=vol_z,
                    moss_sig=cur_moss,
                    is_adverse_long_shock=adv_long_shock,
                    is_adverse_short_shock=adv_short_shock,
                    max_slots=6,
                    max_unbep_slots=2,
                )
                for ev in paper_events:
                    logger.info("V23 Paper Simulator: %s", ev)

            cycles += 1
            if max_cycles is not None and cycles >= max_cycles:
                break
            await asyncio.sleep(interval_seconds)
    finally:
        await service.shutdown()


if __name__ == "__main__":
    asyncio.run(run_worker_loop())

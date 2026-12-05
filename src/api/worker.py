"""Async Background Worker for Periodic Ingestion & Real-Time Signal Publishing."""

from __future__ import annotations

import asyncio
import logging

from src.api.engine_service import SignalIntelligenceService
from src.core.schemas import AssetSymbol

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
# Prevent httpx/httpcore from logging query-string API keys in plaintext
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)
logger = logging.getLogger("rt_market.worker")


async def run_worker_loop(interval_seconds: int = 60, max_cycles: int | None = None) -> None:
    service = SignalIntelligenceService()
    await service.startup()
    logger.info(
        "Signal worker started (bus=%s, store=%s)",
        service.bus.backend_mode,
        service.store.backend_mode,
    )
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

            from src.meridix.platform_store import MeridixPlatformStore
            from src.quant.chart_annotations import generate_causal_chart_annotations

            p_store = MeridixPlatformStore()
            for asset, sig in signals.items():
                logger.info(
                    "Published %s -> %s (score=%+.2f, blackout=%s)",
                    asset.value,
                    sig.direction.value,
                    sig.composite_score,
                    sig.blackout_active,
                )
                ref_px = float(sig.risk_plan.entry_price) if (sig.risk_plan and sig.risk_plan.entry_price > 0) else 0.0
                if not sig.blackout_active and ref_px > 0:
                    eff_dir = sig.direction.value
                    eff_sl = sig.risk_plan.stop_loss if sig.risk_plan else None
                    eff_tp1 = sig.risk_plan.take_profit_1 if sig.risk_plan else None
                    eff_tp2 = sig.risk_plan.take_profit_2 if sig.risk_plan else None

                    # Sync with 1H SMC/ICT Auto-Draw LIVE setup when aligned with HTF Bias
                    if "BUY" not in eff_dir.upper() and "SELL" not in eff_dir.upper():
                        try:
                            bars_1h = await service.store.get_bars(asset, "1H", limit=240)
                            if len(bars_1h) >= 35:
                                times_u = [int(b.timestamp_utc.timestamp()) for b in bars_1h]
                                ann = generate_causal_chart_annotations(
                                    times_u,
                                    [float(b.open) for b in bars_1h],
                                    [float(b.high) for b in bars_1h],
                                    [float(b.low) for b in bars_1h],
                                    [float(b.close) for b in bars_1h],
                                    [float(b.volume) for b in bars_1h],
                                )
                                live_setups = [p for p in ann.get("positions", []) if p.get("status") == "LIVE"]
                                if live_setups:
                                    latest_live = live_setups[-1]
                                    l_side = str(latest_live.get("side") or "").upper()
                                    if l_side == "SHORT" and sig.htf_bias <= -0.25:
                                        eff_dir = "SELL"
                                        eff_sl = float(latest_live["sl"])
                                        eff_tp2 = float(latest_live["tp"])
                                        eff_tp1 = round(ref_px - 0.5 * abs(ref_px - eff_tp2), 2)
                                    elif l_side == "LONG" and sig.htf_bias >= 0.25:
                                        eff_dir = "BUY"
                                        eff_sl = float(latest_live["sl"])
                                        eff_tp2 = float(latest_live["tp"])
                                        eff_tp1 = round(ref_px + 0.5 * abs(eff_tp2 - ref_px), 2)
                        except Exception:
                            pass

                    paper_events = p_store.process_paper_signal_and_prices(
                        asset=asset.value,
                        live_price=ref_px,
                        direction=eff_dir,
                        stop_loss=eff_sl,
                        tp1=eff_tp1,
                        tp2=eff_tp2,
                    )
                    for ev in paper_events:
                        logger.info("Paper Simulator: %s", ev)
            cycles += 1
            if max_cycles is not None and cycles >= max_cycles:
                break
            await asyncio.sleep(interval_seconds)
    finally:
        await service.shutdown()


if __name__ == "__main__":
    asyncio.run(run_worker_loop())

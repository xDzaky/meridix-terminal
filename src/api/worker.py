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
                    paper_events = p_store.process_paper_signal_and_prices(
                        asset=asset.value,
                        live_price=ref_px,
                        direction=sig.direction.value,
                        stop_loss=sig.risk_plan.stop_loss if sig.risk_plan else None,
                        tp1=sig.risk_plan.take_profit_1 if sig.risk_plan else None,
                        tp2=sig.risk_plan.take_profit_2 if sig.risk_plan else None,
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

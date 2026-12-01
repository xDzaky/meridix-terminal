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

            for asset, sig in signals.items():
                logger.info(
                    "Published %s -> %s (score=%+.2f, blackout=%s)",
                    asset.value,
                    sig.direction.value,
                    sig.composite_score,
                    sig.blackout_active,
                )
            cycles += 1
            if max_cycles is not None and cycles >= max_cycles:
                break
            await asyncio.sleep(interval_seconds)
    finally:
        await service.shutdown()


if __name__ == "__main__":
    asyncio.run(run_worker_loop())

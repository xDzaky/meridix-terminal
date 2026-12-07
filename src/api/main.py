"""FastAPI REST & WebSocket Server (`src/api/main.py`).

Implements all endpoints in PRD Section 7.3 plus real-time chart overlays,
news feed, backtest tearsheet, and static dashboard serving.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any, Literal

from fastapi import Depends, FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from src.api.auth import (
    AuthUser,
    clear_role_cache,
    get_current_user,
    get_optional_user,
    require_super_admin,
)
from src.api.billing_webhooks import router as billing_webhooks_router
from src.api.engine_service import SignalIntelligenceService
from src.backtest.multiyear_engine import MultiYearBacktestEngine
from src.core.config import PROJECT_ROOT, get_settings
from src.core.redis_bus import SIGNALS_LIVE_STREAM
from src.core.schemas import (
    AssetSymbol,
    BacktestSummary,
    ChartOverlayBar,
    CompositeSignal,
    MacroOnChainContext,
    MultiYearBacktestRequest,
    MultiYearBacktestResponse,
    ScoredNewsItem,
)
from src.data_lake.loader_duckdb import get_data_lake
from src.terminal.api_router import (
    router as terminal_router,
)
from src.terminal.api_router import (
    start_autonomous_engine,
    stop_autonomous_engine,
)

DASHBOARD_DIST_DIR = PROJECT_ROOT / "dashboard" / "dist"
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)


class EvaluateRequest(BaseModel):
    timeframe: str = Field(default="1H", pattern=r"^(1m|5m|15m|30m|1H|4H|1D)$")
    account_equity_usd: float = Field(default=100_000.0, ge=100.0, le=100_000_000.0)
    risk_pct: float = Field(default=0.75, ge=0.50, le=1.00)
    force_blackout: bool = False


class AgentAnalyzeRequest(BaseModel):
    asset: AssetSymbol = AssetSymbol.XAUUSD


class BlackoutCalendarResponse(BaseModel):
    blackout_active: bool
    blackout_reason: str | None
    events: list[dict[str, Any]]


async def _query_hyperliquid_onchain_status(
    *,
    network: str,
    user_main_address: str,
    builder_wallet: str,
) -> tuple[list[dict[str, Any]], int]:
    """Query Hyperliquid /info for `extraAgents` and `maxBuilderFee` (tenths of bps)."""
    import httpx

    info_url = (
        "https://api.hyperliquid.xyz/info"
        if network == "HYPERLIQUID_MAINNET"
        else "https://api.hyperliquid-testnet.xyz/info"
    )
    extra_agents: list[dict[str, Any]] = []
    max_builder_fee = 0
    try:
        async with httpx.AsyncClient(timeout=8.0) as hc:
            r_agents = await hc.post(info_url, json={"type": "extraAgents", "user": user_main_address})
            if r_agents.status_code == 200 and isinstance(r_agents.json(), list):
                extra_agents = r_agents.json()
            r_fee = await hc.post(
                info_url,
                json={"type": "maxBuilderFee", "user": user_main_address, "builder": builder_wallet},
            )
            if r_fee.status_code == 200:
                val = r_fee.json()
                if isinstance(val, (int, float)):
                    max_builder_fee = int(val)
                elif isinstance(val, str) and val.isdigit():
                    max_builder_fee = int(val)
    except Exception:
        pass
    return extra_agents, max_builder_fee


def create_app(service_override: SignalIntelligenceService | None = None) -> FastAPI:
    settings = get_settings()
    engine = service_override or SignalIntelligenceService(settings=settings)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        await engine.bus.connect()
        await engine.store.connect()

        async def _background_warmup() -> None:
            try:
                await engine.bootstrap_market_data()
                await engine.evaluate_all_assets(timeframe="1H")
                engine._initialized = True
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logging.getLogger(__name__).warning("Background warmup warning: %s", exc)

        warmup_task = asyncio.create_task(_background_warmup())
        if os.getenv("MERIDIX_DISABLE_AUTOPILOT_LOOP", "") != "1":
            start_autonomous_engine()
        try:
            yield
        finally:
            await stop_autonomous_engine()
            warmup_task.cancel()
            await engine.shutdown()

    app = FastAPI(
        title="XAU & BTC Real-Time Market Signal Intelligence API",
        version="1.0.0",
        description="Multi-factor confluence engine for Spot Gold (XAU/USD) & Bitcoin (BTC/USDT).",
        lifespan=lifespan,
    )
    app.state.engine = engine
    from src.api.rate_limiter import SlidingWindowRateLimiter, classify_rate_limit
    from src.core.logging_security import install_secret_redaction_filter

    install_secret_redaction_filter()
    rate_limiter = SlidingWindowRateLimiter(redis_url=settings.redis_url)
    app.state.rate_limiter = rate_limiter

    env_cors = os.getenv("CORS_ALLOWED_ORIGINS", "").strip()
    cors_origins = (
        [o.strip() for o in env_cors.split(",") if o.strip() and "*" not in o]
        if env_cors
        else list(settings.cors_origin_list)
    )
    cors_regex = os.getenv("CORS_ALLOWED_ORIGIN_REGEX", r"^https://([a-z0-9-]+\.)?meridix\.pages\.dev$").strip()
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_origin_regex=cors_regex,
        allow_credentials=True,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-Requested-With", "X-Meridix-Nonce"],
    )
    app.include_router(billing_webhooks_router)
    app.include_router(terminal_router)

    @app.middleware("http")
    async def security_and_ratelimit_middleware(request: Request, call_next: Any) -> Any:
        import hmac as _hmac

        path = request.url.path
        # SEC-03: Origin Bypass Protection (enforced whenever MERIDIX_ORIGIN_SECRET is configured)
        origin_secret = os.getenv("MERIDIX_ORIGIN_SECRET", "").strip()
        if (
            origin_secret
            and path.startswith("/api/")
            and path not in {"/api/v1/health"}
            and not path.startswith("/api/v1/webhooks/")
            and request.method != "OPTIONS"
        ):
            provided = request.headers.get("X-Meridix-Origin-Secret", "")
            if not provided or not _hmac.compare_digest(provided, origin_secret):
                return JSONResponse(
                    status_code=403,
                    content={"detail": "Direct origin access forbidden. Route traffic via Cloudflare Edge."},
                )

        # SEC-04: Real Redis Sliding-Window Rate Limiter (with in-memory fallback)
        rl_limit = 120
        rl_remaining = 120
        if path.startswith("/api/") and path != "/api/v1/health" and request.method != "OPTIONS":
            client_ip = (
                request.headers.get("CF-Connecting-IP")
                or (request.client.host if request.client else "unknown")
            )
            bucket, rl_limit = classify_rate_limit(path)
            auth_hdr = request.headers.get("Authorization", "")
            subject = f"{client_ip}:{hash(auth_hdr) & 0xFFFFFFFF}" if auth_hdr else client_ip
            decision = rate_limiter.check(f"{bucket}:{subject}", limit=rl_limit, window_sec=60)
            rl_remaining = decision.remaining
            if not decision.allowed:
                return JSONResponse(
                    status_code=429,
                    content={"detail": "Rate limit exceeded. Please slow down."},
                    headers={
                        "Retry-After": str(decision.retry_after_sec),
                        "X-RateLimit-Limit": str(decision.limit),
                        "X-RateLimit-Remaining": "0",
                    },
                )

        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["X-RateLimit-Limit"] = str(rl_limit)
        response.headers["X-RateLimit-Remaining"] = str(rl_remaining)
        return response

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(_req: Request, _exc: Exception) -> JSONResponse:
        return JSONResponse(
            status_code=500,
            content={
                "error": {
                    "code": "internal_error",
                    "message": "An unexpected server error occurred.",
                }
            },
        )

    @app.get("/health")
    @app.get("/api/v1/health")
    async def healthcheck() -> dict[str, Any]:
        db_ok = await engine.store.healthcheck()
        redis_ok = await engine.bus.ping()
        return {
            "status": "healthy" if (db_ok and redis_ok) else "degraded",
            "execution_mode": settings.execution_mode,
            "bus_backend": engine.bus.backend_mode,
            "db_backend": engine.store.backend_mode,
        }

    @app.get("/api/v1/signals/latest", response_model=CompositeSignal)
    async def get_latest_signal(
        asset: AssetSymbol = Query(default=AssetSymbol.XAUUSD, description="XAU/USD or BTC/USDT"),
    ) -> CompositeSignal:
        sig = await engine.store.get_latest_signal(asset)
        if sig is None:
            signals = await engine.evaluate_all_assets(timeframe="1H")
            sig = signals.get(asset)
        if sig is None:
            raise HTTPException(status_code=404, detail=f"No signal available for {asset.value}")
        return sig

    @app.get("/api/v1/signals", response_model=dict[str, CompositeSignal])
    async def get_all_latest_signals() -> dict[str, CompositeSignal]:
        out: dict[str, CompositeSignal] = {}
        for sym in (AssetSymbol.XAUUSD, AssetSymbol.BTCUSDT):
            sig = await engine.store.get_latest_signal(sym)
            if sig is None:
                refreshed = await engine.evaluate_all_assets(timeframe="1H")
                return {k.value: v for k, v in refreshed.items()}
            out[sym.value] = sig
        return out

    @app.get("/api/v1/signals/history", response_model=list[CompositeSignal])
    async def get_signal_history(
        asset: AssetSymbol | None = Query(default=None),
        limit: int = Query(default=20, ge=1, le=100),
    ) -> list[CompositeSignal]:
        return await engine.store.get_signal_history(asset=asset, limit=limit)

    @app.post("/api/v1/signals/evaluate", response_model=dict[str, CompositeSignal])
    async def evaluate_signals_endpoint(body: EvaluateRequest) -> dict[str, CompositeSignal]:
        signals = await engine.evaluate_all_assets(
            timeframe=body.timeframe,
            account_equity_usd=body.account_equity_usd,
            risk_pct=body.risk_pct,
            force_blackout=body.force_blackout,
        )
        return {k.value: v for k, v in signals.items()}

    @app.post("/api/v1/agents/analyze", response_model=CompositeSignal)
    async def run_agent_deep_analysis(body: AgentAnalyzeRequest) -> CompositeSignal:
        return await engine.run_on_demand_agent_analysis(asset=body.asset)

    @app.get("/api/v1/context/macro-onchain", response_model=MacroOnChainContext)
    async def get_macro_onchain_context() -> MacroOnChainContext:
        return await engine.get_macro_onchain_context()

    @app.get("/api/v1/calendar/blackouts", response_model=BlackoutCalendarResponse)
    async def get_calendar_blackouts() -> BlackoutCalendarResponse:
        active, reason, events = engine.get_calendar_blackouts()
        return BlackoutCalendarResponse(
            blackout_active=active,
            blackout_reason=reason,
            events=[ev.model_dump(mode="json") for ev in events],
        )

    @app.get("/api/v1/market/bars", response_model=list[ChartOverlayBar])
    async def get_market_bars(
        asset: AssetSymbol = Query(default=AssetSymbol.XAUUSD),
        timeframe: str = Query(default="1H", pattern=r"^(1m|5m|15m|30m|1H|4H|1D|1W)$"),
        limit: int = Query(default=120, ge=30, le=260),
    ) -> list[ChartOverlayBar]:
        eff_tf = "15m" if timeframe in {"1m", "5m", "30m"} else timeframe
        return await engine.get_chart_bars_with_overlays(asset=asset, timeframe=eff_tf, limit=limit)

    @app.get("/api/v1/news/recent", response_model=list[ScoredNewsItem])
    async def get_recent_news(
        asset: AssetSymbol = Query(default=AssetSymbol.XAUUSD),
        limit: int = Query(default=8, ge=1, le=30),
    ) -> list[ScoredNewsItem]:
        return await engine.get_recent_news(asset=asset, limit=limit)

    @app.get("/api/v1/backtest/summary", response_model=dict[str, BacktestSummary])
    async def get_backtest_summary(
        timeframe: str = Query(default="1H", pattern=r"^(1H|4H)$"),
    ) -> dict[str, BacktestSummary]:
        xau_bt = await engine.get_backtest_summary(AssetSymbol.XAUUSD, timeframe=timeframe)
        btc_bt = await engine.get_backtest_summary(AssetSymbol.BTCUSDT, timeframe=timeframe)
        return {
            AssetSymbol.XAUUSD.value: xau_bt,
            AssetSymbol.BTCUSDT.value: btc_bt,
        }

    @app.post("/api/v1/backtest/run", response_model=MultiYearBacktestResponse)
    async def run_multiyear_backtest(body: MultiYearBacktestRequest) -> MultiYearBacktestResponse:
        bt_engine = MultiYearBacktestEngine()
        return await asyncio.to_thread(bt_engine.run, body)

    @app.post("/api/v1/backtest/v9")
    async def run_v9_sniper_backtest(
        asset: str = "XAU/USD",
        strategy_mode: str = "BALANCED_V8",
        start_date: str = "2025-01-01",
        end_date: str = "2026-12-02",
    ) -> dict[str, Any]:
        from src.backtest.v9_sniper_runner import _load_pure_real_1h_dataframe, run_v9_simulation
        from src.quant.quant_alpha_v4 import load_fred_macro_pit

        sym = AssetSymbol.BTCUSDT if "BTC" in asset.upper() else AssetSymbol.XAUUSD
        mode = "SNIPER_A_PLUS" if strategy_mode.upper() == "SNIPER_A_PLUS" else "BALANCED_V8"

        def _exec() -> dict[str, Any]:
            import numpy as np
            import pandas as pd

            df, src, pure_1h = _load_pure_real_1h_dataframe(sym, start_date, end_date)
            macro = load_fred_macro_pit(df["timestamp_utc"], sym)
            s_idx = max(200, int(np.searchsorted(df["timestamp_utc"], pd.Timestamp(start_date, tz="UTC"))))
            m = run_v9_simulation(
                df, sym, s_idx, macro, strategy_mode=mode, data_source=src, pure_real_1h=pure_1h
            )
            return {
                "asset": m.asset,
                "strategy_mode": m.strategy_mode,
                "period": m.period,
                "data_source": m.data_source,
                "pure_real_1h": m.pure_real_1h,
                "initial_idr": m.initial_idr,
                "final_idr": m.final_idr,
                "net_return_pct": m.net_return_pct,
                "total_trades": m.total_trades,
                "win_rate_pct": m.win_rate_pct,
                "non_sl_rate_pct": m.non_sl_rate_pct,
                "full_sl_rate_pct": m.full_sl_rate_pct,
                "sl_avoided_by_filters": m.sl_avoided_by_filters,
                "profit_factor": m.profit_factor,
                "expectancy_r": m.expectancy_r,
                "sharpe_ratio": m.sharpe_ratio,
                "max_drawdown_pct": m.max_drawdown_pct,
                "yearly_breakdown": m.yearly_breakdown,
                "sl_lift_report": m.sl_lift_report.model_dump(mode="json") if m.sl_lift_report else None,
                "evidence_dossiers": [d.model_dump(mode="json") for d in m.evidence_dossiers[-60:]],
                "methodology": {
                    "method_name": f"V9/V15 Sniper & Confluence Engine ({mode})",
                    "indicators_used": [
                        "EMA 50/200 & 5/9 EMA",
                        "SuperTrend (10,3) + 20 EMA",
                        "Session VWAP",
                        "ICT Order Block / FVG / Breaker",
                        "Bollinger Bands (20,2) & CCI (20)",
                        "Avoid-to-Trade-News Cool-Down Filter",
                        "Support/Resistance Break & Retest",
                    ],
                    "rules_summary": "Zero-lookahead HTF trend alignment, ATR risk ladder, Early-BEP shield, and FRED/News blackout protection.",
                },
            }

        return await asyncio.to_thread(_exec)

    _chart_history_cache: dict[tuple[str, str, int], tuple[float, dict[str, Any]]] = {}

    @app.get("/api/v1/chart/history")
    async def get_chart_history(
        asset: str = Query(default="XAU/USD"),
        timeframe: str = Query(default="1H"),
        limit: int = Query(default=1500, ge=10, le=10000),
        user: AuthUser | None = Depends(get_optional_user),
    ) -> dict[str, Any]:
        """Serve merged real-time + historical OHLCV bars; enforces Glass-Box Paywall for unsubscribed users."""
        import time as _time

        from src.meridix.billing_guard import is_subscription_active
        from src.meridix.platform_store import MeridixPlatformStore

        sub_active = False
        if user is not None:
            sub_active = await asyncio.to_thread(
                lambda: is_subscription_active(MeridixPlatformStore(), user.id, role=user.role)
            )

        sym = AssetSymbol.BTCUSDT if "BTC" in asset.upper() else AssetSymbol.XAUUSD
        tf_norm_map = {
            "1M": "1m", "5M": "5m", "15M": "15m", "30M": "30m",
            "1H": "1H", "4H": "4H", "1D": "1D",
        }
        tf_key = tf_norm_map.get(timeframe.upper(), "1H")
        cache_key = (sym.value, tf_key, limit)
        cached_entry = _chart_history_cache.get(cache_key)
        now_mono = _time.monotonic()
        if cached_entry and (now_mono - cached_entry[0]) < 15.0:
            full_payload = cached_entry[1]
            if not sub_active:
                last_bars = full_payload.get("bars", [])
                latest_px = float(last_bars[-1]["close"]) if last_bars else 0.0
                return {
                    "asset": sym.value,
                    "timeframe": tf_key,
                    "source": full_payload.get("source", "locked"),
                    "locked": True,
                    "subscription_required": True,
                    "upgrade_url": "/app/billing",
                    "latest_price": latest_px,
                    "total_bars": 0,
                    "bars": [],
                    "annotations": {"zones": [], "lines": [], "positions": []},
                }
            return full_payload

        live_bars_rows: list[dict[str, Any]] = []
        live_source = "local_history"

        # 1. Fast direct live klines (<3s) so BTC/XAU are NEVER delayed behind TradingView
        async def _fetch_fast_live() -> tuple[list[dict[str, Any]], str]:
            import httpx

            rows: list[dict[str, Any]] = []
            async with httpx.AsyncClient(timeout=3.5) as hc:
                if sym == AssetSymbol.BTCUSDT:
                    # Try Bybit v5 public klines first (fast, unblocked, real-time BTCUSDT)
                    bybit_tf = {"1m": "1", "5m": "5", "15m": "15", "30m": "30", "1H": "60", "4H": "240", "1D": "D"}[tf_key]
                    try:
                        resp = await hc.get(
                            "https://api.bybit.com/v5/market/kline",
                            params={"category": "linear", "symbol": "BTCUSDT", "interval": bybit_tf, "limit": min(limit, 1000)},
                        )
                        if resp.status_code == 200:
                            klist = resp.json().get("result", {}).get("list", [])
                            for k in reversed(klist):
                                ts_ms = int(k[0])
                                rows.append(
                                    {
                                        "timestamp_utc": pd.to_datetime(ts_ms, unit="ms", utc=True),
                                        "open": float(k[1]),
                                        "high": float(k[2]),
                                        "low": float(k[3]),
                                        "close": float(k[4]),
                                        "volume": float(k[5]),
                                    }
                                )
                            if rows:
                                return rows, "live:bybit_realtime"
                    except Exception:
                        pass

                    # Fallback 2: Gate.io public futures candlesticks
                    gate_tf = {"1m": "1m", "5m": "5m", "15m": "15m", "30m": "30m", "1H": "1h", "4H": "4h", "1D": "1d"}[tf_key]
                    try:
                        resp = await hc.get(
                            "https://api.gateio.ws/api/v4/futures/usdt/candlesticks",
                            params={"contract": "BTC_USDT", "interval": gate_tf, "limit": min(limit, 1000)},
                        )
                        if resp.status_code == 200:
                            for k in resp.json():
                                rows.append(
                                    {
                                        "timestamp_utc": pd.to_datetime(int(k["t"]), unit="s", utc=True),
                                        "open": float(k["o"]),
                                        "high": float(k["h"]),
                                        "low": float(k["l"]),
                                        "close": float(k["c"]),
                                        "volume": float(k.get("v", 0.0)),
                                    }
                                )
                            if rows:
                                return rows, "live:gateio_realtime"
                    except Exception:
                        pass

                # Fallback 3 (BTC & XAU): Yahoo Finance intraday/hourly real-time chart
                yf_sym = "BTC-USD" if sym == AssetSymbol.BTCUSDT else "GC=F"
                yf_iv = {"1m": "1m", "5m": "5m", "15m": "15m", "30m": "30m", "1H": "60m", "4H": "60m", "1D": "1d"}[tf_key]
                yf_rng = {"1m": "1d", "5m": "5d", "15m": "5d", "30m": "1mo", "1H": "3mo", "4H": "6mo", "1D": "2y"}[tf_key]
                try:
                    resp = await hc.get(
                        f"https://query1.finance.yahoo.com/v8/finance/chart/{yf_sym}",
                        params={"interval": yf_iv, "range": yf_rng},
                        headers={"User-Agent": "Mozilla/5.0"},
                    )
                    if resp.status_code == 200:
                        res = resp.json()["chart"]["result"][0]
                        ts_arr = res.get("timestamp", [])
                        q = res["indicators"]["quote"][0]
                        for idx_t, t_sec in enumerate(ts_arr):
                            op, hi, lo, cl = q["open"][idx_t], q["high"][idx_t], q["low"][idx_t], q["close"][idx_t]
                            if op is None or hi is None or lo is None or cl is None:
                                continue
                            rows.append(
                                {
                                    "timestamp_utc": pd.to_datetime(int(t_sec), unit="s", utc=True),
                                    "open": float(op),
                                    "high": float(hi),
                                    "low": float(lo),
                                    "close": float(cl),
                                    "volume": float(q["volume"][idx_t] or 1.0),
                                }
                            )
                        if rows:
                            return rows, f"live:yahoo_{yf_sym}"
                except Exception:
                    pass
            return [], "local_history"

        import pandas as pd

        live_bars_rows, live_source = await _fetch_fast_live()

        # Also pull latest bars from engine.store as an instant fallback if network is blocked
        if not live_bars_rows:
            try:
                stored = await engine.store.get_bars(sym, tf_key, limit=min(limit, 300))
                if stored:
                    live_source = "store_live"
                    for b in stored:
                        live_bars_rows.append(
                            {
                                "timestamp_utc": pd.to_datetime(b.timestamp_utc, utc=True),
                                "open": float(b.open),
                                "high": float(b.high),
                                "low": float(b.low),
                                "close": float(b.close),
                                "volume": float(b.volume),
                            }
                        )
            except Exception:
                pass

        def _load_hist() -> dict[str, Any]:
            from src.backtest.v9_sniper_runner import _load_pure_real_1h_dataframe
            from src.quant.indicators import ema
            from src.quant.indicators_v15 import rolling_vwap

            frames: list[pd.DataFrame] = []
            src = live_source
            pure_real = True

            df_live = pd.DataFrame()
            if live_bars_rows:
                df_live = pd.DataFrame(live_bars_rows)
                df_live["timestamp_utc"] = pd.to_datetime(df_live["timestamp_utc"], utc=True)
                if tf_key == "4H":
                    df_live = (
                        df_live.set_index("timestamp_utc")
                        .resample("4h", label="right", closed="right")
                        .agg({"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"})
                        .dropna(subset=["open", "close"])
                        .reset_index()
                    )
                elif tf_key == "1H":
                    df_live["timestamp_utc"] = df_live["timestamp_utc"].dt.floor("h")
                elif tf_key == "1D":
                    df_live["timestamp_utc"] = df_live["timestamp_utc"].dt.floor("d")
                df_live = (
                    df_live.sort_values("timestamp_utc")
                    .drop_duplicates(subset=["timestamp_utc"], keep="last")
                    .reset_index(drop=True)
                )

            if tf_key in {"1H", "4H", "1D"} or df_live.empty:
                df, hist_src, hist_real = _load_pure_real_1h_dataframe(sym, "2026-01-01", "2026-12-31")
                hist_is_synthetic = (
                    not hist_real
                    or "fallback" in hist_src.lower()
                    or "synthetic" in hist_src.lower()
                    or "deterministic" in hist_src.lower()
                )
                # NEVER splice synthetic/offline fallback bars with real live exchange candles
                if not hist_is_synthetic or df_live.empty:
                    work = df[["timestamp_utc", "open", "high", "low", "close", "volume"]].copy()
                    work["timestamp_utc"] = pd.to_datetime(work["timestamp_utc"], utc=True)
                    if tf_key == "4H":
                        work = (
                            work.set_index("timestamp_utc")
                            .resample("4h", label="right", closed="right")
                            .agg({"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"})
                            .dropna(subset=["open", "close"])
                            .reset_index()
                        )
                    elif tf_key == "1D":
                        work = (
                            work.set_index("timestamp_utc")
                            .resample("1d", label="right", closed="right")
                            .agg({"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"})
                            .dropna(subset=["open", "close"])
                            .reset_index()
                        )
                    if not df_live.empty and not work.empty:
                        live_start = df_live["timestamp_utc"].min()
                        work = work[work["timestamp_utc"] < live_start]
                        # Verify price continuity (<12% jump) before prepending historical archive
                        if not work.empty:
                            last_hist_close = float(work.iloc[-1]["close"])
                            first_live_open = float(df_live.iloc[0]["open"])
                            if last_hist_close > 0 and abs(first_live_open - last_hist_close) / last_hist_close < 0.12:
                                frames.append(work)
                                src = f"{hist_src}+{live_source}"
                                pure_real = hist_real
                    elif not work.empty:
                        frames.append(work)
                        src = hist_src
                        pure_real = not hist_is_synthetic

            if not df_live.empty:
                frames.append(df_live)

            merged = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
            if not merged.empty:
                merged = (
                    merged.sort_values("timestamp_utc")
                    .drop_duplicates(subset=["timestamp_utc"], keep="last")
                    .tail(limit)
                    .reset_index(drop=True)
                )
                # Final defensive spike filter: drop isolated >25% cross-source glitch candles
                if len(merged) >= 3:
                    keep_mask = [True] * len(merged)
                    c_vals = merged["close"].to_numpy(dtype=float)
                    for i_c in range(1, len(c_vals) - 1):
                        prev_c = c_vals[i_c - 1]
                        curr_c = c_vals[i_c]
                        next_c = c_vals[i_c + 1]
                        if prev_c > 0 and abs(curr_c - prev_c) / prev_c > 0.25 and abs(next_c - prev_c) / prev_c < 0.15:
                            keep_mask[i_c] = False
                    merged = merged.loc[keep_mask].reset_index(drop=True)

            closes = merged["close"].to_numpy(dtype=float) if not merged.empty else []
            opens = merged["open"].to_numpy(dtype=float) if not merged.empty else []
            highs = merged["high"].to_numpy(dtype=float) if not merged.empty else []
            lows = merged["low"].to_numpy(dtype=float) if not merged.empty else []
            vols = merged["volume"].to_numpy(dtype=float) if ("volume" in merged.columns and not merged.empty) else []
            e50 = ema(closes, 50) if len(closes) else []
            e200 = ema(closes, 200) if len(closes) else []
            vw, _ = rolling_vwap(highs, lows, closes, vols, window=24) if len(closes) else ([], [])
            # Compute causal VWAP +/- 2 sigma bands (Image 3: VWAP Upper/Lower Band)
            vw_up: list[float] = []
            vw_lo: list[float] = []
            if len(closes):
                import numpy as np

                for idx_v in range(len(closes)):
                    s0 = max(0, idx_v - 23)
                    sd_v = float(np.std(closes[s0 : idx_v + 1] - vw[s0 : idx_v + 1], ddof=0))
                    vw_up.append(round(float(vw[idx_v]) + 2.0 * sd_v, 2))
                    vw_lo.append(round(float(vw[idx_v]) - 2.0 * sd_v, 2))

            from src.quant.chart_annotations import generate_causal_chart_annotations

            times_unix = [
                int(row["timestamp_utc"].timestamp()) if hasattr(row["timestamp_utc"], "timestamp") else 0
                for _, row in merged.iterrows()
            ]
            ann = (
                generate_causal_chart_annotations(times_unix, opens, highs, lows, closes, vols)
                if len(closes) >= 30
                else {"zones": [], "lines": [], "positions": [], "bb_upper": [], "bb_lower": []}
            )
            bb_hi = ann.get("bb_upper", [])
            bb_lo = ann.get("bb_lower", [])

            bars = []
            for idx, row in merged.iterrows():
                ts_val = row["timestamp_utc"]
                unix_sec = times_unix[idx]
                bars.append(
                    {
                        "time": unix_sec,
                        "timestamp_utc": ts_val.isoformat(),
                        "open": round(float(row["open"]), 2),
                        "high": round(float(row["high"]), 2),
                        "low": round(float(row["low"]), 2),
                        "close": round(float(row["close"]), 2),
                        "volume": round(float(row.get("volume", 0.0)), 4),
                        "ema_50": round(float(e50[idx]), 2),
                        "ema_200": round(float(e200[idx]), 2),
                        "vwap": round(float(vw[idx]), 2),
                        "vwap_upper": vw_up[idx] if idx < len(vw_up) else None,
                        "vwap_lower": vw_lo[idx] if idx < len(vw_lo) else None,
                        "bb_upper": round(float(bb_hi[idx]), 2) if idx < len(bb_hi) else None,
                        "bb_lower": round(float(bb_lo[idx]), 2) if idx < len(bb_lo) else None,
                    }
                )
            return {
                "asset": sym.value,
                "timeframe": tf_key,
                "source": src,
                "pure_real": pure_real,
                "total_bars": len(bars),
                "bars": bars,
                "annotations": {
                    "zones": ann.get("zones", []),
                    "lines": ann.get("lines", []),
                    "positions": ann.get("positions", []),
                },
            }

        result = await asyncio.to_thread(_load_hist)
        if len(_chart_history_cache) >= 16:
            _chart_history_cache.clear()
        _chart_history_cache[cache_key] = (now_mono, result)
        if not sub_active:
            last_bars = result.get("bars", [])
            latest_px = float(last_bars[-1]["close"]) if last_bars else 0.0
            return {
                "asset": sym.value,
                "timeframe": tf_key,
                "source": result.get("source", "locked"),
                "locked": True,
                "subscription_required": True,
                "upgrade_url": "/app/billing",
                "latest_price": latest_px,
                "total_bars": 0,
                "bars": [],
                "annotations": {"zones": [], "lines": [], "positions": []},
            }
        return result

    @app.get("/api/v1/analysis-history")
    async def get_analysis_history(limit: int = Query(default=40, ge=5, le=200)) -> dict[str, Any]:
        """Return entry history with full analytical reasoning (where & why each entry triggered)."""
        from src.analytics.knowledge_archive import KnowledgeArchive

        def _load() -> dict[str, Any]:
            summary = KnowledgeArchive().get_summary(limit=limit)
            return {
                "counts": summary.get("counts", {}),
                "entries": summary.get("recent_lessons", []),
                "analyses": summary.get("recent_analyses", []),
            }

        return await asyncio.to_thread(_load)

    @app.get("/api/v1/public/track-record")
    async def get_public_track_record(days: int = Query(default=30, ge=1, le=365)) -> dict[str, Any]:
        """Public anonymous aggregate forward-test track record (zero strategy IP or PII leak)."""
        from src.meridix.platform_store import MeridixPlatformStore

        return await asyncio.to_thread(lambda: MeridixPlatformStore().get_public_track_record(days=days))

    @app.get("/api/v1/meridix/me")
    async def get_meridix_me(user: AuthUser = Depends(get_current_user)) -> dict[str, Any]:
        """Return authenticated user profile, RBAC role, subscription & 4-light wallet readiness."""
        from src.meridix.billing_guard import is_subscription_active
        from src.meridix.platform_store import MeridixPlatformStore

        def _load() -> dict[str, Any]:
            store = MeridixPlatformStore()
            sub_active = is_subscription_active(store, user.id, role=user.role)
            profile = store.get_profile(user.id) or {}
            wallet = store.get_active_wallet(user.id)
            ov = store.get_platform_overview(user_id=user.id)
            bot_cfg = ov.get("bot_config") or {}
            wallet_connected = wallet is not None
            agent_verified = bool(wallet and wallet.get("agent_verified"))
            builder_fee_approved = bool(wallet and wallet.get("builder_fee_approved"))
            bot_enabled = bool(bot_cfg.get("bot_enabled")) and sub_active and agent_verified and builder_fee_approved

            if not sub_active:
                bot_status = "LOCKED"
            elif not (wallet_connected and agent_verified and builder_fee_approved):
                bot_status = "WALLET REQUIRED"
            elif bot_enabled:
                bot_status = "ACTIVE 24/7"
            else:
                bot_status = "PAUSED"

            return {
                "user_id": user.id,
                "email": user.email or profile.get("email") or "",
                "role": str(profile.get("role") or user.role),
                "wallet_address": str((wallet or {}).get("user_main_address") or profile.get("wallet_address") or ""),
                "agent_address": str((wallet or {}).get("agent_public_address") or ""),
                "network": str((wallet or {}).get("network") or "HYPERLIQUID_TESTNET"),
                "subscription_active": sub_active,
                "subscription_required": not sub_active,
                "wallet_connected": wallet_connected,
                "agent_verified": agent_verified,
                "builder_fee_approved": builder_fee_approved,
                "bot_enabled": bot_enabled,
                "bot_status_label": bot_status,
            }

        return await asyncio.to_thread(_load)

    @app.get("/api/v1/meridix/pnl-calendar")
    async def get_meridix_pnl_calendar(
        year: int = Query(default=2026, ge=2020, le=2030),
        month: int = Query(default=12, ge=1, le=12),
        network: Literal["testnet", "mainnet", "paper"] = Query(default="testnet"),
        user: AuthUser = Depends(get_current_user),
    ) -> dict[str, Any]:
        """Return AXIOM-style daily PnL calendar from real CLOSED user_positions (requires active subscription)."""
        from src.meridix.billing_guard import is_subscription_active
        from src.meridix.platform_store import MeridixPlatformStore

        store = MeridixPlatformStore()
        sub_active = await asyncio.to_thread(lambda: is_subscription_active(store, user.id, role=user.role))
        if not sub_active:
            raise HTTPException(
                status_code=402,
                detail={"code": "SUBSCRIPTION_REQUIRED", "upgrade_url": "/app/billing"},
            )
        return await asyncio.to_thread(
            lambda: store.get_user_monthly_pnl_calendar(
                user_id=user.id, year=year, month=month, network=network
            )
        )

    @app.get("/api/v1/meridix/supabase/status")
    async def get_meridix_supabase_status() -> dict[str, Any]:
        """Return Supabase Free-Plan sync status, cache hits, and rate-limit telemetry (never exposes secret key)."""
        from src.meridix.supabase_store import get_supabase_client

        return get_supabase_client().get_status()

    @app.get("/api/v1/meridix/paper/portfolio")
    async def get_meridix_paper_portfolio(user: AuthUser = Depends(get_current_user)) -> dict[str, Any]:
        """Return 100% real persistent Paper Forward-Test balance, unrealized PnL, positions, and equity curve."""
        from src.meridix.platform_store import MeridixPlatformStore

        live_prices: dict[str, float] = {}
        for sym in (AssetSymbol.XAUUSD, AssetSymbol.BTCUSDT):
            sig = await engine.store.get_latest_signal(sym)
            if sig is not None and sig.risk_plan is not None and sig.risk_plan.entry_price > 0:
                live_prices[sym.value] = float(sig.risk_plan.entry_price)

        return await asyncio.to_thread(
            lambda: MeridixPlatformStore().get_paper_portfolio_summary(
                user_id=user.id,
                live_prices=live_prices,
            )
        )

    @app.post("/api/v1/meridix/paper/configure")
    async def configure_meridix_paper_account(
        payload: dict[str, Any],
        user: AuthUser = Depends(get_current_user),
    ) -> dict[str, Any]:
        """Set or reset user's Paper Demo capital ($25–$100,000) and toggle 24/7 paper simulation."""
        from src.meridix.platform_store import MeridixPlatformStore

        init_bal = float(payload["initial_balance_usd"]) if "initial_balance_usd" in payload else None
        enabled = bool(payload["paper_enabled"]) if "paper_enabled" in payload else None
        risk_pct = float(payload["risk_per_trade_pct"]) if "risk_per_trade_pct" in payload else None
        reset = bool(payload.get("reset", False))

        return await asyncio.to_thread(
            lambda: MeridixPlatformStore().configure_paper_account(
                user_id=user.id,
                initial_balance_usd=init_bal,
                paper_enabled=enabled,
                risk_per_trade_pct=risk_pct,
                reset=reset,
            )
        )

    @app.get("/api/v1/meridix/overview")
    async def get_meridix_overview(user: AuthUser = Depends(get_current_user)) -> dict[str, Any]:
        """Return authenticated user's MERIDIX overview (strips admin/IP fields for non-SUPER_ADMIN)."""
        from src.analytics.knowledge_archive import KnowledgeArchive
        from src.meridix.platform_store import MeridixPlatformStore

        def _load() -> dict[str, Any]:
            from src.meridix.billing_guard import is_subscription_active

            store = MeridixPlatformStore()
            sub_active = is_subscription_active(store, user.id, role=user.role)
            ov = store.get_platform_overview(user_id=user.id)
            ov["subscription_active"] = sub_active
            ov["subscription_required"] = not sub_active
            if user.role == "SUPER_ADMIN":
                arch = KnowledgeArchive().get_summary(limit=8)
                ov["recent_lessons"] = arch.get("recent_lessons", [])
                ov["recent_analyses"] = arch.get("recent_analyses", [])
            else:
                # Strict RBAC IP & Admin Data Shield (FIX-01 / FIX-04)
                ov.pop("revenue", None)
                ov.pop("stats", None)
                ov.pop("playbooks", None)
                ov.pop("weights", None)
                ov.pop("builder_revenue", None)
                ov["recent_lessons"] = []
                ov["recent_analyses"] = []
                if isinstance(ov.get("bot_config"), dict):
                    ov["bot_config"]["strategy_mode"] = "Meridix Balanced 24/7"
                    if not sub_active:
                        ov["bot_config"]["bot_enabled"] = False
            if not sub_active:
                ov["positions"] = []
            return ov

        return await asyncio.to_thread(_load)

    @app.get("/api/v1/public/config")
    async def get_public_runtime_config() -> dict[str, Any]:
        """Public frontend runtime config (NEVER includes service_role or jwt_secret)."""
        from src.meridix.crypto_vault import MERIDIX_BUILDER_WALLET

        pro_bps = int(os.getenv("BUILDER_FEE_TENTHS_BPS_PRO", "100"))
        desk_bps = int(os.getenv("BUILDER_FEE_TENTHS_BPS_DESK", "50"))
        max_fee_rate = os.getenv("BUILDER_MAX_FEE_RATE", "0.1%").strip() or "0.1%"
        default_net = (
            "HYPERLIQUID_MAINNET"
            if os.getenv("HYPERLIQUID_NETWORK", "testnet").strip().lower() == "mainnet"
            else "HYPERLIQUID_TESTNET"
        )
        return {
            "supabase_url": os.getenv("SUPABASE_URL", "").strip(),
            "supabase_anon_key": (
                os.getenv("SUPABASE_ANON_KEY") or os.getenv("SUPABASE_PUBLISHABLE_KEY") or ""
            ).strip(),
            "builder_wallet": os.getenv("BUILDER_WALLET_ADDRESS", MERIDIX_BUILDER_WALLET).strip(),
            "builder_fee_tenths_bps_pro": pro_bps,
            "builder_fee_tenths_bps_desk": desk_bps,
            "builder_max_fee_rate": max_fee_rate,
            "default_network": default_net,
        }

    @app.get("/api/v1/meridix/wallet/nonce")
    async def get_wallet_ownership_nonce(
        address: str = Query(..., min_length=42, max_length=42),
        user: AuthUser = Depends(get_current_user),
    ) -> dict[str, Any]:
        """Issue a single-use 5-minute EIP-191 ownership nonce bound to (user.id, address)."""
        from src.meridix.platform_store import MeridixPlatformStore

        addr = address.strip()
        if not addr.startswith("0x") or len(addr) != 42:
            raise HTTPException(status_code=400, detail="Valid 42-char EVM address (0x...) is required.")

        return await asyncio.to_thread(
            lambda: MeridixPlatformStore().issue_wallet_nonce(user_id=user.id, address=addr, ttl_sec=300)
        )

    @app.post("/api/v1/meridix/wallet/connect")
    async def connect_meridix_wallet(
        payload: dict[str, Any],
        user: AuthUser = Depends(get_current_user),
    ) -> dict[str, Any]:
        """Step 1 Non-Custodial Connect: verify single-use nonce + EIP-191 signature on ALL networks."""
        from src.meridix.platform_store import MeridixPlatformStore

        addr = str(payload.get("user_main_address") or "").strip()
        if not addr.startswith("0x") or len(addr) != 42:
            raise HTTPException(status_code=400, detail="Valid 42-char EVM wallet address (0x...) is required.")
        net = str(payload.get("network") or "HYPERLIQUID_TESTNET").strip().upper()
        if net not in {"HYPERLIQUID_TESTNET", "HYPERLIQUID_MAINNET"}:
            net = "HYPERLIQUID_TESTNET"

        nonce_id = str(payload.get("nonce_id") or "").strip()
        nonce_msg = str(payload.get("nonce_message") or "").strip()
        sig_hex = str(payload.get("signature") or "").strip()
        if not nonce_id or not nonce_msg or not sig_hex:
            raise HTTPException(
                status_code=400,
                detail="nonce_id, nonce_message, and EIP-191 signature are required on all networks.",
            )

        store = MeridixPlatformStore()
        # 1. Single-use anti-replay nonce consumption
        nonce_ok = await asyncio.to_thread(
            lambda: store.consume_wallet_nonce(
                nonce_id=nonce_id,
                user_id=user.id,
                address=addr,
                nonce_message=nonce_msg,
            )
        )
        if not nonce_ok:
            raise HTTPException(status_code=400, detail="Invalid, expired, or already-used wallet nonce.")

        # 2. Cryptographic EIP-191 personal_sign recovery
        try:
            from eth_account import Account
            from eth_account.messages import encode_defunct

            recovered = Account.recover_message(encode_defunct(text=nonce_msg), signature=sig_hex)
            if recovered.lower() != addr.lower():
                raise HTTPException(status_code=400, detail="Wallet signature signer does not match user_main_address.")
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Invalid EIP-191 wallet signature: {exc}") from exc

        # Never trust client-supplied builder_fee_approved; require on-chain verification step
        def _exec() -> dict[str, Any]:
            res = store.connect_non_custodial_wallet(
                user_id=user.id,
                user_main_address=addr,
                network=net,  # type: ignore[arg-type]
                builder_fee_approved=False,
                approved_max_fee_bps=0,
                agent_verified=False,
            )
            is_mainnet = net == "HYPERLIQUID_MAINNET"
            res["chain_id"] = 42161 if is_mainnet else 421614
            res["signature_chain_id"] = "0xa4b1" if is_mainnet else "0x66eee"
            res["hyperliquid_chain"] = "Mainnet" if is_mainnet else "Testnet"
            res["builder_max_fee_rate"] = os.getenv("BUILDER_MAX_FEE_RATE", "0.1%").strip() or "0.1%"
            return res

        return await asyncio.to_thread(_exec)

    @app.post("/api/v1/meridix/wallet/broadcast-hl-action")
    async def broadcast_hyperliquid_signed_action(
        payload: dict[str, Any],
        user: AuthUser = Depends(get_current_user),
    ) -> dict[str, Any]:
        """Relay a user-signed Hyperliquid EIP-712 action (ApproveAgent / ApproveBuilderFee) to /exchange."""
        _ = user
        import httpx

        net = str(payload.get("network") or "HYPERLIQUID_TESTNET").strip().upper()
        action = payload.get("action")
        nonce = payload.get("nonce")
        signature = payload.get("signature")
        if not isinstance(action, dict) or not nonce or not signature:
            raise HTTPException(status_code=400, detail="action, nonce, and signature are required.")
        action_type = str(action.get("type") or "")
        if action_type not in {"approveAgent", "approveBuilderFee"}:
            raise HTTPException(status_code=400, detail="Only approveAgent and approveBuilderFee actions are permitted.")

        hl_url = (
            "https://api.hyperliquid.xyz/exchange"
            if net == "HYPERLIQUID_MAINNET"
            else "https://api.hyperliquid-testnet.xyz/exchange"
        )
        try:
            async with httpx.AsyncClient(timeout=10.0) as hc:
                resp = await hc.post(hl_url, json={"action": action, "nonce": nonce, "signature": signature})
                body = resp.json() if resp.headers.get("content-type", "").startswith("application/json") else {"raw": resp.text}
                return {"status_code": resp.status_code, "hyperliquid": body}
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"Hyperliquid broadcast error: {exc}") from exc

    @app.post("/api/v1/meridix/wallet/verify-onchain")
    async def verify_meridix_wallet_onchain(
        payload: dict[str, Any],
        user: AuthUser = Depends(get_current_user),
    ) -> dict[str, Any]:
        """Query Hyperliquid /info (extraAgents & maxBuilderFee) and unlock READY_TO_TRADE only if both pass."""
        from src.meridix.crypto_vault import MERIDIX_BUILDER_WALLET
        from src.meridix.platform_store import MeridixPlatformStore

        net = str(payload.get("network") or "HYPERLIQUID_TESTNET").strip().upper()
        if net not in {"HYPERLIQUID_TESTNET", "HYPERLIQUID_MAINNET"}:
            net = "HYPERLIQUID_TESTNET"

        store = MeridixPlatformStore()
        wallet = await asyncio.to_thread(lambda: store.get_user_wallet(user_id=user.id, network=net))
        if wallet is None:
            raise HTTPException(status_code=404, detail="No wallet connected for this network. Complete Step 1 first.")

        user_main = str(wallet["user_main_address"])
        expected_agent = str(wallet["agent_public_address"]).lower()
        builder_addr = os.getenv("BUILDER_WALLET_ADDRESS", MERIDIX_BUILDER_WALLET).strip()
        required_bps = int(os.getenv("BUILDER_FEE_TENTHS_BPS_DESK", "50"))

        extra_agents, max_builder_fee = await _query_hyperliquid_onchain_status(
            network=net,
            user_main_address=user_main,
            builder_wallet=builder_addr,
        )

        import time as _time

        now_ms = int(_time.time() * 1000)
        agent_ok = False
        for item in extra_agents:
            addr_val = str(item.get("address") or "").lower()
            valid_until = int(item.get("validUntil") or 0)
            if addr_val == expected_agent and (valid_until == 0 or valid_until > now_ms):
                agent_ok = True
                break

        fee_ok = int(max_builder_fee) >= required_bps
        updated = await asyncio.to_thread(
            lambda: store.mark_wallet_onchain_verified(
                user_id=user.id,
                network=net,
                agent_verified=agent_ok,
                builder_fee_approved=fee_ok,
                approved_max_fee_bps=int(max_builder_fee) if fee_ok else 0,
            )
        )
        return {
            **updated,
            "ready_to_trade": bool(agent_ok and fee_ok),
            "required_min_fee_bps": required_bps,
            "verified_max_builder_fee_bps": int(max_builder_fee),
            "detail": (
                "CONNECTED & VERIFIED ON-CHAIN"
                if (agent_ok and fee_ok)
                else (
                    "Agent not yet registered on Hyperliquid"
                    if not agent_ok
                    else f"Builder fee approval ({max_builder_fee} tenths-bps) below minimum ({required_bps})"
                )
            ),
        }

    @app.post("/api/v1/meridix/bot/config")
    async def update_meridix_bot_config(
        payload: dict[str, Any],
        user: AuthUser = Depends(get_current_user),
    ) -> dict[str, Any]:
        """Update authenticated user's bot config with strict safe risk/leverage guardrails (FIX-04)."""
        from src.meridix.platform_store import MeridixPlatformStore

        bot_enabled = bool(payload.get("bot_enabled", True))
        strategy_mode = str(payload.get("strategy_mode") or "V21_DUAL_MODE_2027")
        tier = str(payload.get("tier") or "PRO").upper()
        risk_pct = float(payload.get("risk_per_trade_pct", 1.0))
        max_lev = int(payload.get("max_leverage", 3))
        max_allowed_risk = 3.0 if (tier == "DESK" or user.role == "SUPER_ADMIN") else 2.0
        max_allowed_lev = 10 if (tier == "DESK" or user.role == "SUPER_ADMIN") else 5

        if risk_pct < 0.25 or risk_pct > max_allowed_risk:
            raise HTTPException(
                status_code=422,
                detail=f"risk_per_trade_pct must be between 0.25% and {max_allowed_risk:.1f}%.",
            )
        if max_lev < 1 or max_lev > max_allowed_lev:
            raise HTTPException(
                status_code=422,
                detail=f"max_leverage must be between 1x and {max_allowed_lev}x.",
            )

        assets = payload.get("enabled_assets")
        enabled_assets = [str(a) for a in assets] if isinstance(assets, list) else ["BTC/USDT", "XAU/USD", "ETH/USDT"]

        def _exec() -> dict[str, Any]:
            store = MeridixPlatformStore()
            if bot_enabled:
                from src.meridix.billing_guard import check_execution_entitlement, is_subscription_active

                if not is_subscription_active(store, user.id, role=user.role):
                    raise LookupError("SUBSCRIPTION_REQUIRED")
                decision = check_execution_entitlement(store, user.id)
                if not decision.allowed:
                    raise PermissionError(f"Bot activation denied: {decision.reason}")
            return store.update_bot_config(
                user_id=user.id,
                bot_enabled=bot_enabled,
                strategy_mode=strategy_mode,
                risk_per_trade_pct=risk_pct,
                max_leverage=max_lev,
                enabled_assets=enabled_assets,
            )

        try:
            return await asyncio.to_thread(_exec)
        except LookupError as exc:
            raise HTTPException(
                status_code=402,
                detail={"code": "SUBSCRIPTION_REQUIRED", "upgrade_url": "/app/billing"},
            ) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

    @app.post("/api/v1/meridix/billing/activate-testnet-pass")
    async def activate_testnet_beta_pass(user: AuthUser = Depends(get_current_user)) -> dict[str, Any]:
        """Activate a free 30-day Testnet Beta Pass (STRICTLY disabled in production or mainnet)."""
        env_name = (os.getenv("ENV") or os.getenv("APP_ENV") or "local").strip().lower()
        hl_net = os.getenv("HYPERLIQUID_NETWORK", "testnet").strip().lower()
        if env_name == "production" or hl_net != "testnet":
            raise HTTPException(
                status_code=403,
                detail="Free Testnet Pass is only available in non-production testnet beta mode.",
            )

        from src.meridix.platform_store import MeridixPlatformStore

        def _grant() -> dict[str, Any]:
            store = MeridixPlatformStore()
            sub = store.grant_pro_subscription(
                user_id=user.id,
                days=30,
                amount_usd=0.0,
                actor_role="SUPER_ADMIN",
            )
            clear_role_cache()
            return {
                "status": "ACTIVE",
                "plan": "TESTNET_BETA_30D",
                "days": 30,
                "subscription_active": True,
                "current_period_end": sub.get("current_period_end"),
            }

        return await asyncio.to_thread(_grant)

    @app.get("/api/v1/meridix/wallet/balance")
    async def get_meridix_wallet_balance(
        network: str = Query(default="HYPERLIQUID_TESTNET"),
        user: AuthUser = Depends(get_current_user),
    ) -> dict[str, Any]:
        """Query Hyperliquid /info clearinghouseState for user's live margin balance."""
        import httpx

        from src.meridix.platform_store import MeridixPlatformStore

        net = network.strip().upper()
        if net not in {"HYPERLIQUID_TESTNET", "HYPERLIQUID_MAINNET"}:
            net = "HYPERLIQUID_TESTNET"
        wallet = await asyncio.to_thread(lambda: MeridixPlatformStore().get_user_wallet(user_id=user.id, network=net))
        if wallet is None:
            return {
                "network": net,
                "wallet_connected": False,
                "account_value_usd": 0.0,
                "withdrawable_usd": 0.0,
                "min_balance_usd": 25.0,
                "deposit_required": True,
                "deposit_url": "https://app.hyperliquid.xyz" if net == "HYPERLIQUID_MAINNET" else "https://app.hyperliquid-testnet.xyz",
            }
        addr = str(wallet["user_main_address"])
        info_url = "https://api.hyperliquid.xyz/info" if net == "HYPERLIQUID_MAINNET" else "https://api.hyperliquid-testnet.xyz/info"
        account_val = 0.0
        withdrawable = 0.0
        try:
            async with httpx.AsyncClient(timeout=6.0) as hc:
                r = await hc.post(info_url, json={"type": "clearinghouseState", "user": addr})
                if r.status_code == 200:
                    data = r.json()
                    ms = data.get("marginSummary") or {}
                    account_val = float(ms.get("accountValue") or 0.0)
                    withdrawable = float(data.get("withdrawable") or 0.0)
        except Exception:
            pass
        return {
            "network": net,
            "wallet_connected": True,
            "user_main_address": addr,
            "account_value_usd": round(account_val, 2),
            "withdrawable_usd": round(withdrawable, 2),
            "min_balance_usd": 25.0,
            "deposit_required": account_val < 25.0,
            "deposit_url": "https://app.hyperliquid.xyz" if net == "HYPERLIQUID_MAINNET" else "https://app.hyperliquid-testnet.xyz",
        }

    @app.post("/api/v1/meridix/admin/kill-switch")
    async def toggle_meridix_kill_switch(
        payload: dict[str, Any],
        request: Request,
        admin: AuthUser = Depends(require_super_admin),
    ) -> dict[str, Any]:
        """SUPER_ADMIN Global Emergency Kill-Switch with audit logging (FIX-01)."""
        from src.meridix.platform_store import MeridixPlatformStore

        active = bool(payload.get("active", False))
        reason = str(payload.get("reason") or ("Manual SUPER_ADMIN emergency halt" if active else "Resumed by SUPER_ADMIN"))
        client_ip = request.client.host if request.client else ""

        def _exec() -> dict[str, Any]:
            store = MeridixPlatformStore()
            res = store.set_global_kill_switch(active=active, reason=reason, actor_role=admin.role)
            store.log_admin_action(
                admin_uid=admin.id,
                action="KILL_SWITCH_ON" if active else "KILL_SWITCH_OFF",
                reason=reason,
                ip_address=client_ip,
            )
            return res

        return await asyncio.to_thread(_exec)

    @app.get("/api/v1/meridix/billing/status")
    async def get_meridix_billing_status(user: AuthUser = Depends(get_current_user)) -> dict[str, Any]:
        """Return Hybrid Billing Gate status for the authenticated user."""
        from dataclasses import asdict

        from src.meridix.billing_guard import check_execution_entitlement
        from src.meridix.platform_store import MeridixPlatformStore

        return await asyncio.to_thread(lambda: asdict(check_execution_entitlement(MeridixPlatformStore(), user.id)))

    @app.post("/api/v1/meridix/admin/grant-pro")
    async def admin_grant_pro_subscription(
        payload: dict[str, Any],
        request: Request,
        admin: AuthUser = Depends(require_super_admin),
    ) -> dict[str, Any]:
        """SUPER_ADMIN endpoint to grant TRADER_PRO subscription for testnet or manual activation."""
        from src.meridix.platform_store import MeridixPlatformStore

        uid = str(payload.get("user_id") or admin.id)
        days = int(payload.get("days", 30))
        amount_usd = float(payload.get("amount_usd", 29.0))
        provider = str(payload.get("provider") or "ADMIN_TESTNET")
        if provider not in {"ADMIN_TESTNET", "MIDTRANS", "STRIPE", "CRYPTO_USDC"}:
            provider = "ADMIN_TESTNET"
        client_ip = request.client.host if request.client else ""

        def _exec() -> dict[str, Any]:
            store = MeridixPlatformStore()
            res = store.grant_pro_subscription(
                user_id=uid,
                days=days,
                amount_usd=amount_usd,
                provider=provider,  # type: ignore[arg-type]
                actor_role=admin.role,
            )
            store.log_admin_action(
                admin_uid=admin.id,
                action="GRANT_PRO",
                reason=f"target={uid} days={days} provider={provider}",
                ip_address=client_ip,
            )
            return res

        return await asyncio.to_thread(_exec)

    @app.get("/api/v1/meridix/admin/revenue")
    async def get_meridix_admin_revenue(
        limit: int = Query(default=15, ge=1, le=100),
        _admin: AuthUser = Depends(require_super_admin),
    ) -> dict[str, Any]:
        """Return Hybrid Revenue Ledger (SUPER_ADMIN only)."""
        from src.meridix.platform_store import MeridixPlatformStore

        return await asyncio.to_thread(lambda: MeridixPlatformStore().get_revenue_summary(limit=limit))

    @app.get("/api/v1/meridix/v22/cycle-intel")
    async def get_v22_cycle_intel(asset: AssetSymbol = Query(default=AssetSymbol.BTCUSDT)) -> dict[str, Any]:
        """Live causal V22 Multi-Repo Cycle-Alpha telemetry (ZigZag, Halving/MVRV, Moss 5-Pillar, Perp Spike Shield)."""
        import numpy as np

        from src.backtest.v9_sniper_runner import _load_pure_real_1h_dataframe
        from src.quant.cycle_alpha_v22 import (
            compute_causal_zigzag_structure,
            compute_halving_cycle_and_mvrv_proxy,
            compute_moss_five_pillar_signal,
            detect_perp_manipulation_spike,
        )
        from src.quant.indicators import atr

        def _compute() -> dict[str, Any]:
            df, _, _ = _load_pure_real_1h_dataframe(asset, "2026-06-01", "2026-12-31")
            opens = df["open"].to_numpy(dtype=np.float64)
            highs = df["high"].to_numpy(dtype=np.float64)
            lows = df["low"].to_numpy(dtype=np.float64)
            closes = df["close"].to_numpy(dtype=np.float64)
            volumes = df["volume"].to_numpy(dtype=np.float64) if "volume" in df.columns else np.ones(len(df))
            ts_list = [t.to_pydatetime() if hasattr(t, "to_pydatetime") else t for t in df["timestamp_utc"].tolist()]
            atr_14 = atr(highs, lows, closes, 14)
            is_btc = asset == AssetSymbol.BTCUSDT

            zz = compute_causal_zigzag_structure(highs, lows, closes, atr_14, min_move_pct=1.4 if is_btc else 0.7)
            cyc = compute_halving_cycle_and_mvrv_proxy(ts_list, closes, is_btc=is_btc)
            moss = compute_moss_five_pillar_signal(opens, highs, lows, closes, volumes, atr_14)
            manip = detect_perp_manipulation_spike(opens, highs, lows, closes, volumes, atr_14)

            return {
                "engine": "V22_CYCLE_ALPHA_2027",
                "asset": asset.value,
                "latest_close": round(float(closes[-1]), 2),
                "zigzag_structure_bias": float(zz["structure_bias"][-1]),
                "zigzag_forming_leg_pct": round(float(zz["forming_leg_pct"][-1]), 2),
                "halving_cycle_progress": round(float(cyc["cycle_progress"][-1]), 4),
                "running_ath_drawdown_pct": round(float(cyc["ath_drawdown"][-1]) * 100.0, 2),
                "mvrv_200d_proxy": round(float(cyc["mvrv_proxy"][-1]), 3),
                "bottom_block_short": bool(cyc["bottom_block_short"][-1]),
                "overheated_block_long": bool(cyc["overheated_block_long"][-1]),
                "moss_five_pillar_score": round(float(moss[-1]), 3),
                "perp_manipulation_blocked": bool(manip[-1]),
            }

        return await asyncio.to_thread(_compute)

    @app.get("/api/v1/meridix/guards/status")
    async def get_meridix_perps_guards_status() -> dict[str, Any]:
        """Return live status of the 5 Hyperliquid Perpetual Futures Safety Guards."""
        from src.meridix.billing_guard import get_builder_param
        from src.meridix.hl_perps_guards import (
            DEFAULT_SZ_DECIMALS,
            MAX_EFFECTIVE_LEVERAGE,
            check_paxg_weekend_and_spread_guard,
        )

        paxg_liq = check_paxg_weekend_and_spread_guard(hl_symbol="PAXG")
        btc_liq = check_paxg_weekend_and_spread_guard(hl_symbol="BTC")
        return {
            "venue": "Hyperliquid Perpetual Futures",
            "builder_param": get_builder_param(),
            "margin_mode": "ISOLATED (is_cross=False)",
            "min_free_margin_pct": 70,
            "max_basis_deviation_pct": 1.5,
            "max_effective_leverage": MAX_EFFECTIVE_LEVERAGE,
            "sz_decimals": DEFAULT_SZ_DECIMALS,
            "paxg_liquidity_guard": {"allowed": paxg_liq.allowed, "reason": paxg_liq.reason},
            "btc_liquidity_guard": {"allowed": btc_liq.allowed, "reason": btc_liq.reason},
        }

    @app.get("/api/v1/knowledge-archive")
    async def get_knowledge_archive(limit: int = Query(default=25, ge=5, le=100)) -> dict[str, Any]:
        """Return archived news, market analyses, technical playbooks, and SL self-learning weights."""
        from src.analytics.knowledge_archive import KnowledgeArchive

        def _load() -> dict[str, Any]:
            return KnowledgeArchive().get_summary(limit=limit)

        return await asyncio.to_thread(_load)

    @app.get("/api/v1/backtest/v15")
    async def run_v15_backtest_endpoint(
        profile: str = Query(default="HYPER_5X"),
        start_date: str = Query(default="2026-01-01"),
        end_date: str = Query(default="2026-11-30"),
    ) -> dict[str, Any]:
        """Run V14/V15 Multi-Horizon backtest with explicit methodology & risk tier."""
        from src.portfolio.v14_multi_horizon import run_v14_jan_nov_2026

        prof = (
            profile
            if profile in {"SAFE_CERTIFIED", "MAX_ALPHA_LONGTERM", "HYPER_5X", "V16_CONVICTION"}
            else "V16_CONVICTION"
        )

        def _exec_v15() -> dict[str, Any]:
            rep = run_v14_jan_nov_2026(
                start_date=start_date,
                end_date=end_date,
                profile=prof,  # type: ignore[arg-type]
                export_report=False,
            )
            return {
                "period": rep.period,
                "profile": rep.profile,
                "initial_idr": rep.initial_idr,
                "final_idr": rep.final_idr,
                "net_return_pct": rep.net_return_pct,
                "total_trades": rep.total_trades,
                "short_term_trades": rep.short_term_trades,
                "long_term_trades": rep.long_term_trades,
                "win_or_bep_rate_pct": rep.win_or_bep_rate_pct,
                "full_sl_rate_pct": rep.full_sl_rate_pct,
                "profit_factor": rep.profit_factor,
                "expectancy_r": rep.expectancy_r,
                "sharpe_ratio": rep.sharpe_ratio,
                "max_drawdown_pct": rep.max_drawdown_pct,
                "mc_95th_max_dd_pct": rep.certification.mc_95th_max_dd_pct,
                "live_ready_verdict": rep.certification.live_ready_verdict,
                "horizon_breakdown": rep.horizon_breakdown,
                "monthly_breakdown": rep.monthly_breakdown,
                "methodology": rep.methodology,
                "recent_entries": [
                    {
                        "trade_id": t.trade_id,
                        "asset": t.asset,
                        "horizon": t.horizon,
                        "side": t.side,
                        "opened_at_utc": t.opened_at_utc.isoformat(),
                        "entry_price": t.entry_price,
                        "stop_loss": t.stop_loss,
                        "exit_reason": t.exit_reason,
                        "realized_r": t.realized_r,
                        "risk_pct": t.risk_pct,
                        "conviction_tier": t.conviction_tier,
                        "pnl_idr": t.pnl_idr,
                        "entry_analysis": t.entry_analysis,
                    }
                    for t in rep.trades[-40:]
                ],
            }

        return await asyncio.to_thread(_exec_v15)

    @app.get("/api/v1/public-intel")
    async def get_public_institutional_intel() -> dict[str, Any]:
        from src.ingestion.public_collectors import (
            fetch_btc_positioning_snapshot,
            fetch_deribit_btc_options_snapshot,
            fetch_mempool_onchain_snapshot,
            fetch_xau_intermarket_snapshot,
        )

        def _fetch() -> dict[str, Any]:
            return {
                "btc_positioning": fetch_btc_positioning_snapshot().model_dump(mode="json"),
                "deribit_options": fetch_deribit_btc_options_snapshot().model_dump(mode="json"),
                "mempool_onchain": fetch_mempool_onchain_snapshot().model_dump(mode="json"),
                "xau_intermarket": fetch_xau_intermarket_snapshot().model_dump(mode="json"),
            }

        return await asyncio.to_thread(_fetch)

    @app.get("/api/v1/mentor-intel")
    async def get_v12_mentor_intel() -> dict[str, Any]:
        from src.ingestion.large_orderbook_walls import fetch_live_large_orderbook_walls
        from src.quant.intermarket_v12 import fetch_intermarket_v12_snapshot

        def _fetch_v12() -> dict[str, Any]:
            return {
                "large_orderbook_walls": fetch_live_large_orderbook_walls().model_dump(mode="json"),
                "intermarket_v12": fetch_intermarket_v12_snapshot().model_dump(mode="json"),
            }

        return await asyncio.to_thread(_fetch_v12)

    @app.get("/api/v1/data-lake/status")
    async def get_data_lake_status() -> dict[str, Any]:
        lake = get_data_lake()
        return {
            "engine": lake.engine_name,
            "datasets": lake.available_datasets(),
        }

    @app.get("/api/v1/autopilot/status")
    async def get_autopilot_status() -> dict[str, Any]:
        status_file = PROJECT_ROOT / "data" / "autopilot_status.json"
        if not status_file.is_file():
            return {"running": False, "message": "No autopilot heartbeat found yet."}
        import orjson

        return {"running": True, "status": orjson.loads(status_file.read_bytes())}

    @app.websocket("/ws/signals")
    async def websocket_signals(ws: WebSocket) -> None:
        import hmac as _hmac

        origin_secret = os.getenv("MERIDIX_ORIGIN_SECRET", "").strip()
        if origin_secret:
            provided = ws.headers.get("X-Meridix-Origin-Secret", "")
            if not provided or not _hmac.compare_digest(provided, origin_secret):
                await ws.close(code=1008, reason="Forbidden origin bypass")
                return

        client_ip = ws.headers.get("CF-Connecting-IP") or (ws.client.host if ws.client else "unknown")
        if not rate_limiter.acquire_ws(client_ip, max_concurrent=5):
            await ws.close(code=1008, reason="Too many concurrent WebSocket connections")
            return

        socket_id = f"{client_ip}:{id(ws)}"
        await ws.accept()
        sub_queue = engine.bus.subscribe()
        allowed_tfs = {"1m", "5m", "15m", "30m", "1H", "4H"}
        active_tf = "30m"
        try:
            # Push initial snapshot immediately upon WebSocket connect
            for sym in (AssetSymbol.XAUUSD, AssetSymbol.BTCUSDT):
                sig = await engine.store.get_latest_signal(sym)
                if sig is not None:
                    await ws.send_json({"type": "signal_snapshot", "data": sig.model_dump(mode="json")})

            while True:
                recv_task = asyncio.create_task(ws.receive_text())
                bus_task = asyncio.create_task(sub_queue.get())
                done, pending = await asyncio.wait(
                    {recv_task, bus_task},
                    timeout=25.0,
                    return_when=asyncio.FIRST_COMPLETED,
                )
                for task in pending:
                    task.cancel()
                if pending:
                    await asyncio.gather(*pending, return_exceptions=True)

                if not done:
                    await ws.send_json({"type": "heartbeat"})
                    continue

                if bus_task in done:
                    stream_name, payload = bus_task.result()
                    if stream_name == SIGNALS_LIVE_STREAM:
                        await ws.send_json({"type": "signal_live", "data": payload})

                if recv_task in done:
                    if not rate_limiter.check_ws_message(socket_id, limit=20, window_sec=60):
                        await ws.close(code=1008, reason="WebSocket message rate limit exceeded")
                        break
                    raw_msg = recv_task.result().strip()
                    action = raw_msg.lower()
                    req_tf = active_tf
                    if raw_msg.startswith("{"):
                        try:
                            parsed = json.loads(raw_msg)
                            action = str(parsed.get("action") or "").strip().lower()
                            cand_tf = str(parsed.get("timeframe") or "").strip()
                            if cand_tf in allowed_tfs:
                                active_tf = cand_tf
                                req_tf = cand_tf
                        except Exception:
                            action = ""
                    if action == "ping":
                        await ws.send_json({"type": "pong"})
                    elif action == "subscribe":
                        await ws.send_json({"type": "subscribed", "timeframe": active_tf})
                    elif action == "refresh":
                        refreshed = await engine.evaluate_all_assets(timeframe=req_tf)
                        for sig in refreshed.values():
                            await ws.send_json({"type": "signal_live", "data": sig.model_dump(mode="json")})
        except (WebSocketDisconnect, asyncio.CancelledError):
            pass
        finally:
            engine.bus.unsubscribe(sub_queue)
            rate_limiter.clear_ws_socket(socket_id)
            rate_limiter.release_ws(client_ip)

    @app.get("/api/v1/replay/month")
    async def get_causal_month_replay(
        symbol: str = Query(default="BTCUSDT"),
        timeframe: str = Query(default="1H", pattern="^(15m|1H|4H)$"),
        year: int = Query(default=2026, ge=2020, le=2030),
        month: int = Query(default=11, ge=1, le=12),
        start_date: str | None = Query(default=None),
        end_date: str | None = Query(default=None),
        initial_equity_usd: float = Query(default=100.0, ge=10.0, le=1_000_000.0),
        user: AuthUser = Depends(get_current_user),
    ) -> dict[str, Any]:
        """1-Month Causal Market Replay endpoint (zero look-ahead, 200 warmup bars + target month)."""
        import calendar
        import time
        from datetime import UTC, datetime
        from pathlib import Path

        import httpx
        import numpy as np
        import pandas as pd

        from src.quant.chart_annotations import generate_causal_replay_payload

        sym_norm = symbol.upper().replace("/", "").replace("-", "")
        is_xau = "XAU" in sym_norm or "PAXG" in sym_norm
        asset_enum = AssetSymbol.XAUUSD if is_xau else AssetSymbol.BTCUSDT
        sym_label = "XAUUSD" if is_xau else "BTCUSDT"
        hl_coin = "PAXG" if is_xau else "BTC"
        hl_interval = {"15m": "15m", "1H": "1h", "4H": "4h"}[timeframe]
        tf_sec = {"15m": 900, "1H": 3600, "4H": 14400}[timeframe]

        if start_date and end_date:
            s_ts = pd.Timestamp(start_date, tz="UTC")
            e_ts = pd.Timestamp(end_date, tz="UTC") + pd.Timedelta(days=1)
            month_label = f"{start_date}_to_{end_date}"
        else:
            last_day = calendar.monthrange(year, month)[1]
            s_ts = pd.Timestamp(f"{year:04d}-{month:02d}-01", tz="UTC")
            e_ts = pd.Timestamp(f"{year:04d}-{month:02d}-{last_day:02d}T23:59:59Z")
            month_label = f"{year:04d}-{month:02d}"

        cache_key = f"{sym_label}:{timeframe}:{month_label}:{initial_equity_usd}:{user.role == 'SUPER_ADMIN'}"
        replay_cache: dict[str, tuple[float, dict[str, Any]]] = getattr(app.state, "_replay_cache", {})
        if not hasattr(app.state, "_replay_cache"):
            app.state._replay_cache = replay_cache
        now_m = time.monotonic()
        cached_item = replay_cache.get(cache_key)
        if cached_item and cached_item[0] > now_m:
            return cached_item[1]

        def _load_replay_df() -> pd.DataFrame:
            if not is_xau and timeframe == "15m" and Path("data/parquet/btc_usdt_5m_2026.csv.gz").is_file():
                raw = pd.read_csv("data/parquet/btc_usdt_5m_2026.csv.gz")
                raw["timestamp_utc"] = pd.to_datetime(raw["timestamp_utc"], utc=True, format="ISO8601")
                return (
                    raw.set_index("timestamp_utc")
                    .resample("15min", label="left", closed="left")
                    .agg({"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"})
                    .dropna(subset=["open", "close"])
                    .reset_index()
                )
            csv_path = Path("data/parquet/xau_usd_1h.csv.gz") if is_xau else Path("data/parquet/btc_usdt_1h.csv.gz")
            if csv_path.is_file():
                raw = pd.read_csv(csv_path)
                raw["timestamp_utc"] = pd.to_datetime(raw["timestamp_utc"], utc=True, format="ISO8601")
                raw = raw.sort_values("timestamp_utc").drop_duplicates(subset=["timestamp_utc"]).reset_index(drop=True)
                if timeframe == "4H":
                    return (
                        raw.set_index("timestamp_utc")
                        .resample("4h", label="left", closed="left")
                        .agg({"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"})
                        .dropna(subset=["open", "close"])
                        .reset_index()
                    )
                return raw[["timestamp_utc", "open", "high", "low", "close", "volume"]]
            return pd.DataFrame()

        df = await asyncio.to_thread(_load_replay_df)
        # Fast Hyperliquid single-call fetch (returns full month + 200 warmup bars in <350ms on VPS!)
        if df.empty or len(df[(df["timestamp_utc"] >= s_ts) & (df["timestamp_utc"] <= e_ts)]) < 200:
            warmup_start_ms = int((s_ts.timestamp() - 210 * tf_sec) * 1000)
            end_ms = int(min(e_ts.timestamp(), datetime.now(UTC).timestamp()) * 1000)
            try:
                async with httpx.AsyncClient(timeout=8.0) as hc:
                    resp = await hc.post(
                        "https://api.hyperliquid.xyz/info",
                        json={
                            "type": "candleSnapshot",
                            "req": {"coin": hl_coin, "interval": hl_interval, "startTime": warmup_start_ms, "endTime": end_ms},
                        },
                    )
                if resp.status_code == 200:
                    hl_rows = resp.json() or []
                    if len(hl_rows) >= 40:
                        df = pd.DataFrame(
                            [
                                {
                                    "timestamp_utc": pd.Timestamp(int(k["t"]), unit="ms", tz="UTC"),
                                    "open": float(k["o"]),
                                    "high": float(k["h"]),
                                    "low": float(k["l"]),
                                    "close": float(k["c"]),
                                    "volume": float(k["v"]),
                                }
                                for k in hl_rows
                            ]
                        )
                        df = df.sort_values("timestamp_utc").drop_duplicates(subset=["timestamp_utc"]).reset_index(drop=True)
            except Exception:
                pass

        if df.empty or len(df[df["timestamp_utc"] >= s_ts]) < 10:
            store_bars = await engine.store.get_bars(asset_enum, timeframe, limit=1200)
            if len(store_bars) < 50:
                store_bars = await engine.store.get_bars(asset_enum, "1H", limit=1200)
            if not store_bars:
                raise HTTPException(status_code=404, detail="No historical bars available for requested replay period.")
            df = pd.DataFrame(
                [
                    {
                        "timestamp_utc": b.timestamp_utc,
                        "open": float(b.open),
                        "high": float(b.high),
                        "low": float(b.low),
                        "close": float(b.close),
                        "volume": float(b.volume),
                    }
                    for b in store_bars
                ]
            )
            df["timestamp_utc"] = pd.to_datetime(df["timestamp_utc"], utc=True)
            df = df.sort_values("timestamp_utc").drop_duplicates(subset=["timestamp_utc"]).reset_index(drop=True)

        target_mask = (df["timestamp_utc"] >= s_ts) & (df["timestamp_utc"] <= e_ts)
        target_indices = df.index[target_mask].tolist()
        if len(target_indices) < 10:
            total = len(df)
            warmup = min(200, max(35, total // 3))
            sub = df.iloc[max(0, total - warmup - 720) :].reset_index(drop=True)
            actual_warmup = min(warmup, max(0, len(sub) - 30))
        else:
            first_idx = target_indices[0]
            last_idx = target_indices[-1]
            start_with_warmup = max(0, first_idx - 200)
            actual_warmup = first_idx - start_with_warmup
            sub = df.iloc[start_with_warmup : last_idx + 1].reset_index(drop=True)

        times_u = [int(t.timestamp()) for t in sub["timestamp_utc"].tolist()]
        opens_a = sub["open"].to_numpy(dtype=np.float64)
        highs_a = sub["high"].to_numpy(dtype=np.float64)
        lows_a = sub["low"].to_numpy(dtype=np.float64)
        closes_a = sub["close"].to_numpy(dtype=np.float64)
        vols_a = sub["volume"].to_numpy(dtype=np.float64)

        payload_out = await asyncio.to_thread(
            generate_causal_replay_payload,
            symbol=sym_label,
            timeframe=timeframe,
            month_label=month_label,
            times=times_u,
            opens=opens_a,
            highs=highs_a,
            lows=lows_a,
            closes=closes_a,
            volumes=vols_a,
            warmup_bars=actual_warmup,
            initial_equity_usd=initial_equity_usd,
            is_admin=(user.role == "SUPER_ADMIN"),
        )
        if len(replay_cache) > 24:
            replay_cache.clear()
        replay_cache[cache_key] = (now_m + 600.0, payload_out)
        return payload_out

    if DASHBOARD_DIST_DIR.is_dir():
        assets_dir = DASHBOARD_DIST_DIR / "assets"
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="dashboard-assets")

        @app.get("/favicon.ico", include_in_schema=False)
        async def serve_favicon() -> Response:
            svg = (
                "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'>"
                "<rect width='32' height='32' rx='8' fill='#050507'/>"
                "<circle cx='16' cy='16' r='10' fill='none' stroke='#00e599' stroke-width='2.2'/>"
                "<path d='M16 6a14 14 0 0 1 0 20M16 6a14 14 0 0 0 0 20M6 16h20' fill='none' stroke='#00e599' stroke-width='1.8'/>"
                "</svg>"
            )
            return Response(content=svg, media_type="image/svg+xml")

        @app.get("/", include_in_schema=False)
        async def serve_landing_page() -> FileResponse:
            landing = DASHBOARD_DIST_DIR / "landing.html"
            if landing.is_file():
                return FileResponse(str(landing))
            return FileResponse(str(DASHBOARD_DIST_DIR / "index.html"))

        @app.get("/onboarding", include_in_schema=False)
        async def serve_onboarding_page() -> FileResponse:
            ob = DASHBOARD_DIST_DIR / "onboarding.html"
            if ob.is_file():
                return FileResponse(str(ob))
            return FileResponse(str(DASHBOARD_DIST_DIR / "index.html"))

        @app.get("/app", include_in_schema=False)
        @app.get("/app/{subpath:path}", include_in_schema=False)
        @app.get("/terminal", include_in_schema=False)
        async def serve_terminal_app(subpath: str = "") -> FileResponse:
            _ = subpath
            terminal = DASHBOARD_DIST_DIR / "terminal.html"
            if terminal.is_file():
                return FileResponse(str(terminal))
            return FileResponse(str(DASHBOARD_DIST_DIR / "index.html"))

        @app.get("/legacy-app", include_in_schema=False)
        @app.get("/dashboard", include_in_schema=False)
        async def serve_dashboard_app() -> FileResponse:
            return FileResponse(str(DASHBOARD_DIST_DIR / "index.html"))

    return app


app = create_app()

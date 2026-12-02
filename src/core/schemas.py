"""Core Pydantic v2 Data Contracts for XAU/USD & BTC/USDT Signal Intelligence Engine (v2)."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class AssetSymbol(StrEnum):
    XAUUSD = "XAU/USD"
    BTCUSDT = "BTC/USDT"


class SignalDirection(StrEnum):
    STRONG_BUY = "STRONG_BUY"
    BUY = "BUY"
    NEUTRAL = "NEUTRAL"
    SELL = "SELL"
    STRONG_SELL = "STRONG_SELL"


class FeedHealthStatus(StrEnum):
    LIVE_VERIFIED = "LIVE_VERIFIED"
    DELAYED_FEED = "DELAYED_FEED"
    SIMULATED_FALLBACK = "SIMULATED_FALLBACK"
    STALE_ERROR = "STALE_ERROR"


class EntryState(StrEnum):
    NOT_OPEN = "NOT_OPEN"
    WAITING_CLOSE = "WAITING_CLOSE"
    TRIGGERED = "TRIGGERED"
    EXPIRED = "EXPIRED"
    BLACKOUT = "BLACKOUT"


class FactorBreakdown(BaseModel):
    model_config = ConfigDict(extra="forbid")

    trend_score: float = Field(..., ge=-1.0, le=1.0)
    smc_score: float = Field(default=0.0, ge=-1.0, le=1.0)
    fundamental_score: float = Field(..., ge=-1.0, le=1.0)
    orderflow_score: float = Field(..., ge=-1.0, le=1.0)
    momentum_score: float = Field(..., ge=-1.0, le=1.0)
    kronos_score: float = Field(..., ge=-1.0, le=1.0)
    news_score: float = Field(..., ge=-1.0, le=1.0)


class SMCStructure(BaseModel):
    model_config = ConfigDict(extra="forbid")

    bias: str  # "BULLISH" | "BEARISH" | "RANGING"
    last_event: str | None = None  # "BULLISH_BOS", "BEARISH_CHOCH", etc.
    weak_high: float | None = None
    strong_low: float | None = None
    nearest_ob_zone: tuple[float, float] | None = None
    eqh_levels: list[float] = Field(default_factory=list)
    eql_levels: list[float] = Field(default_factory=list)
    smc_score: float = Field(..., ge=-1.0, le=1.0)


class TimeMachineOdds(BaseModel):
    model_config = ConfigDict(extra="forbid")

    iterations: int = 10_000
    seed: int
    horizon_bars: int
    prob_tp1_first: float = Field(..., ge=0.0, le=1.0)
    prob_sl_first: float = Field(..., ge=0.0, le=1.0)
    prob_still_open: float = Field(..., ge=0.0, le=1.0)
    expected_r: float
    verdict: str  # "POSITIVE_EDGE" | "COIN_FLIP" | "NEGATIVE_EDGE"


class RiskFirewallResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    passed: bool
    failed_rules: list[str] = Field(default_factory=list)
    daily_pnl_pct: float = 0.0
    trades_today: int = 0
    cooldown_remaining_min: int = 0
    entry_state: EntryState = EntryState.WAITING_CLOSE
    orb_signal: str | None = None


class RiskPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    entry_price: float = Field(..., gt=0.0)
    stop_loss: float = Field(..., gt=0.0)
    take_profit_1: float = Field(..., gt=0.0)
    take_profit_2: float = Field(..., gt=0.0)
    trailing_stop_rule: str = "SuperTrend(10,3) on H1/H4"
    atr_14: float = Field(..., gt=0.0)
    risk_reward_ratio: float = Field(..., ge=0.0)
    suggested_risk_pct: float = Field(..., ge=0.0, le=1.0)
    suggested_position_qty: float = Field(default=0.0, ge=0.0)
    tp1_allocation_pct: float = Field(default=40.0)
    tp2_allocation_pct: float = Field(default=40.0)
    tp3_trailing_pct: float = Field(default=20.0)
    correlation_penalty_applied: bool = False


class AgentSynthesis(BaseModel):
    model_config = ConfigDict(extra="forbid")

    bull_thesis: list[str] = Field(default_factory=list)
    bear_thesis: list[str] = Field(default_factory=list)
    key_invalidation_level: float
    macro_regime_summary: str
    confidence_adjustment: float = Field(..., ge=-10.0, le=10.0)


class CompositeSignal(BaseModel):
    model_config = ConfigDict(extra="forbid")

    signal_id: str
    timestamp_utc: datetime
    asset: AssetSymbol
    timeframe: str
    direction: SignalDirection
    composite_score: float = Field(..., ge=-100.0, le=100.0)
    htf_bias: float = Field(default=0.0, ge=-1.0, le=1.0)
    session_tag: str = Field(default="GLOBAL")
    feed_health: FeedHealthStatus = FeedHealthStatus.LIVE_VERIFIED
    feed_source: str = "canonical"
    feed_warning: str | None = None
    execution_allowed: bool = True
    entry_state: EntryState = EntryState.TRIGGERED
    blackout_active: bool
    blackout_reason: str | None = None
    factors: FactorBreakdown
    smc: SMCStructure | None = None
    regime: str = "UNKNOWN"
    adx: float | None = None
    key_levels: dict[str, float] = Field(default_factory=dict)
    risk_plan: RiskPlan | None = None
    timemachine: TimeMachineOdds | None = None
    firewall: RiskFirewallResult | None = None
    agent_synthesis: AgentSynthesis | None = None
    source_timestamps: dict[str, datetime]


class OHLCVBar(BaseModel):
    model_config = ConfigDict(extra="forbid")

    timestamp_utc: datetime
    asset: AssetSymbol
    timeframe: str
    open: float = Field(..., gt=0.0)
    high: float = Field(..., gt=0.0)
    low: float = Field(..., gt=0.0)
    close: float = Field(..., gt=0.0)
    volume: float = Field(default=0.0, ge=0.0)
    taker_buy_volume: float = Field(default=0.0, ge=0.0)
    taker_sell_volume: float = Field(default=0.0, ge=0.0)
    open_interest: float | None = None
    funding_rate: float | None = None
    is_closed: bool = True


class ChartOverlayBar(BaseModel):
    timestamp_utc: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float
    ema_50: float | None = None
    ema_200: float | None = None
    supertrend: float | None = None
    supertrend_dir: int = 1
    vwap: float | None = None


class ScoredNewsItem(BaseModel):
    event_id: str
    published_utc: datetime
    asset: AssetSymbol
    source: str
    source_weight: float = Field(default=1.0, gt=0.0)
    headline: str
    url: str | None = None
    tags: list[str] = Field(default_factory=list)
    is_live_source: bool = False
    prob_positive: float = Field(..., ge=0.0, le=1.0)
    prob_negative: float = Field(..., ge=0.0, le=1.0)
    prob_neutral: float = Field(..., ge=0.0, le=1.0)
    sentiment_score: float = Field(..., ge=-1.0, le=1.0)


class MacroCalendarEvent(BaseModel):
    event_id: str
    name: str
    currency: str = "USD"
    impact: str = "HIGH_IMPACT"
    scheduled_utc: datetime
    blackout_start_utc: datetime
    blackout_end_utc: datetime
    is_active_now: bool = False


class MacroOnChainContext(BaseModel):
    timestamp_utc: datetime
    real_yield_10y: float
    real_yield_delta_20d: float
    dxy_broad_index: float
    dxy_roc_20d: float
    fed_funds_rate: float
    yield_curve_10y2y: float = 0.25
    cme_fedwatch_cut_prob_pct: float = 58.0
    gold_silver_ratio: float = 84.5
    cpi_yoy: float
    core_pce_yoy: float
    breakeven_10y: float
    cftc_gold_net_long: float
    cftc_gold_percentile_52w: float
    us_net_liquidity_bn: float
    us_net_liquidity_roc_28d: float
    btc_etf_5d_netflow_musd: float
    btc_etf_zscore: float
    btc_mvrv_zscore: float
    btc_exchange_netflow_7d_btc: float
    btc_funding_rate: float
    btc_funding_zscore_30d: float
    btc_open_interest_usd: float
    btc_coinbase_premium_bps: float = 12.5
    btc_perp_annualized_basis_pct: float = 9.2
    xau_btc_rolling_corr_30d: float
    hrp_weights: dict[str, float]
    portfolio_cvar_95: float


class FactorDiagnosticItem(BaseModel):
    factor: str
    rank_ic_4: float
    rank_ic_12: float
    rank_ic_24: float
    status: str  # "CONSTRUCTIVE" | "NEUTRAL" | "INVERSION_WARNING"


class BacktestSummary(BaseModel):
    asset: AssetSymbol
    timeframe: str
    bars_evaluated: int
    total_trades: int
    sample_status: str = "VALID"
    round_trip_cost_bps: float = 2.5
    win_rate: float
    profit_factor: float
    sharpe_ratio: float | None = None
    sortino_ratio: float | None = None
    max_drawdown_pct: float
    total_return_pct: float
    rank_ic: float
    icir: float
    factor_ablation: list[FactorDiagnosticItem] = Field(default_factory=list)
    zero_lookahead_verified: bool = True


# ---------------------------------------------------------------------------
# v3 Institutional Investor Workflow, True BEP & Multi-Year Backtester Schemas
# ---------------------------------------------------------------------------


class MarketRegime(StrEnum):
    TRENDING = "TRENDING"
    RANGING = "RANGING"
    HIGH_VOL = "HIGH_VOL"


class PositionLifecycleState(StrEnum):
    OPEN_INITIAL = "OPEN_INITIAL"
    BEP_ARMED = "BEP_ARMED"
    TP2_PARTIAL = "TP2_PARTIAL"
    RUNNER_TRAIL = "RUNNER_TRAIL"
    TIME_STOP = "TIME_STOP"
    CLOSED = "CLOSED"


class CapitalConfig(BaseModel):
    initial_balance: float = Field(10_000_000.0, gt=0.0)
    currency: Literal["IDR", "USD"] = "IDR"
    usd_idr_rate: float = Field(16_000.0, gt=0.0)
    risk_per_trade_pct: float = Field(1.0, ge=0.25, le=2.0)
    max_daily_loss_pct: float = Field(2.0, ge=0.5, le=5.0)
    max_trades_per_day: int = Field(3, ge=1, le=10)
    max_leverage: float = Field(20.0, ge=1.0, le=100.0)
    account_type: Literal["STANDARD", "CENT_NANO"] = "STANDARD"
    allow_micro_lot_override: bool = False  # False = block if 0.01 lot XAU > 2% risk


class BEPConfig(BaseModel):
    enabled: bool = True
    trigger_r_multiple: float = Field(1.5, ge=0.5, le=3.0)       # v7 Delayed BEP (+1.5R)
    ranging_trigger_r_multiple: float = Field(1.2, ge=0.4, le=2.5)
    partial_close_tp1_pct: float = Field(0.20, ge=0.0, le=0.8)   # v7 20% TP1
    partial_close_tp2_pct: float = Field(0.40, ge=0.0, le=0.8)   # v7 40% TP2 (40% Runner)
    tp2_r_multiple: float = Field(3.0, ge=1.2, le=5.0)
    ranging_tp2_r_multiple: float = Field(2.2, ge=1.0, le=4.0)
    bep_atr_buffer: float = Field(0.10, ge=0.0, le=0.5)
    trailing_enabled: bool = True
    trailing_atr_mult: float = Field(2.5, ge=0.8, le=4.0)
    time_stop_bars: int = Field(28, ge=4, le=120)


class MultiYearBacktestRequest(BaseModel):
    asset: Literal["XAU/USD", "BTC/USDT"] = "XAU/USD"
    timeframe: Literal["15m", "1h", "4h", "1H", "4H"] = "1h"
    start_date: str = "2020-01-01"
    end_date: str = "2026-12-01"
    capital: CapitalConfig = Field(default_factory=CapitalConfig)
    bep_rules: BEPConfig = Field(default_factory=BEPConfig)
    walk_forward: bool = True


class CapitalSizingResult(BaseModel):
    allowed: bool
    status: str  # "OK" | "CAPITAL_GUARD_WARNING" | "DAILY_LOSS_BLOCKED" | "MAX_TRADES_BLOCKED"
    warning: str | None = None
    equity_usd: float
    equity_idr: float
    effective_risk_pct: float
    drawdown_throttle_active: bool = False
    risk_usd: float
    units: float
    lots: float
    min_lot_risk_pct: float


class TradeRecord(BaseModel):
    trade_id: int
    entry_time: datetime
    exit_time: datetime
    side: Literal["LONG", "SHORT"]
    regime: Literal["TRENDING", "RANGING", "HIGH_VOL"]
    entry_price: float
    exit_price: float
    sl_price: float
    bep_price: float | None = None
    tp1_price: float
    tp2_price: float
    bep_triggered: bool
    tp1_hit: bool = False
    tp2_hit: bool = False
    exit_reason: Literal["SL", "BEP", "TP1_TP2", "TRAILING_STOP", "TIME_STOP"]
    units: float
    gross_pnl_usd: float
    fees_usd: float
    net_pnl_usd: float
    net_pnl_idr: float
    r_multiple: float
    equity_after_usd: float
    equity_after_idr: float


class EquityPoint(BaseModel):
    timestamp_utc: datetime
    equity_usd: float
    equity_idr: float
    drawdown_pct: float
    close_price: float


class WalkForwardWindowResult(BaseModel):
    window_id: int
    is_start: str
    is_end: str
    oos_start: str
    oos_end: str
    oos_trades: int
    oos_net_return_pct: float
    oos_win_rate_pct: float
    oos_profit_factor: float
    oos_rank_ic: float


class MultiYearBacktestSummary(BaseModel):
    asset: str
    timeframe: str
    period: str
    data_source: str
    bars_evaluated: int
    initial_balance_idr: float
    final_balance_idr: float
    initial_balance_usd: float
    final_balance_usd: float
    currency: Literal["IDR", "USD"] = "IDR"
    usd_idr_rate: float = 16_000.0
    net_return_pct: float
    cagr_pct: float
    total_trades: int
    win_rate_pct: float
    bep_rate_pct: float
    profit_factor: float
    expectancy_r: float
    sharpe_ratio: float
    sortino_ratio: float
    calmar_ratio: float
    max_drawdown_pct: float
    oos_rank_ic: float
    blocked_by_capital_guard: int = 0
    yearly_breakdown: dict[str, dict[str, Any]] = Field(default_factory=dict)
    factor_ablation: list[FactorDiagnosticItem] = Field(default_factory=list)
    walk_forward_windows: list[WalkForwardWindowResult] = Field(default_factory=list)


class MultiYearBacktestResponse(BaseModel):
    summary: MultiYearBacktestSummary
    equity_curve: list[EquityPoint]
    trades: list[TradeRecord]
    chart_bars: list[dict[str, Any]] = Field(default_factory=list)
    loss_autopsy_summary: dict[str, Any] = Field(default_factory=dict)


# ---------------------------------------------------------------------------
# v5 Automated Stop-Loss Autopsy, Meta-Labeling & 6-Gate Certification Schemas
# ---------------------------------------------------------------------------


class LossAutopsyRecord(BaseModel):
    trade_id: int
    asset: Literal["XAU/USD", "BTC/USDT"]
    setup_name: str
    exit_reason: str
    realized_r: float
    mae_r: float
    mfe_r: float
    post_sl_mfe_12bars_r: float
    failure_bucket: Literal[
        "WIN_OR_BEP",
        "SL_WICK_STOPHUNT",
        "SL_PROFIT_GIVEBACK",
        "SL_ADVERSE_REGIME",
        "SL_SPREAD_OR_SHOCK",
    ]
    entry_features: dict[str, float] = Field(default_factory=dict)
    actionable_insight: str


class MetaLabelPrediction(BaseModel):
    primary_side: Literal[1, -1]
    prob_win: float = Field(..., ge=0.0, le=1.0)
    decision: Literal["VETO", "HALF_SIZE", "FULL_SIZE", "HIGH_CONVICTION"]
    size_multiplier: float = Field(..., ge=0.0, le=1.25)
    model_trained_until_utc: datetime
    oos_brier_score: float


class CertificationReport(BaseModel):
    asset: str
    passed_all_gates: bool
    gate_results: dict[str, bool]
    oos_profit_factor: float
    oos_expectancy_r: float
    stress_2x_cost_pf: float
    param_perturbation_min_pf: float
    mc_95th_max_dd_pct: float
    live_ready_verdict: Literal["CERTIFIED_FOR_LIVE", "NEEDS_CALIBRATION", "REJECTED_OVERFIT"]


# ---------------------------------------------------------------------------
# v6 Forex/Crypto Leverage, Context Candlestick, SL Recovery & Autonomous Schemas
# ---------------------------------------------------------------------------


class LeverageAccountConfig(BaseModel):
    initial_balance: float = Field(10_000_000.0, gt=0.0)
    currency: Literal["IDR", "USD"] = "IDR"
    usd_idr_rate: float = Field(16_000.0, gt=0.0)
    xau_account_type: Literal["STANDARD_100OZ", "CENT_MICRO_1OZ"] = "CENT_MICRO_1OZ"
    xau_account_leverage: int = Field(200, ge=10, le=500)
    btc_account_leverage: int = Field(10, ge=1, le=50)
    max_effective_leverage_xau: float = Field(10.0, le=20.0)
    max_effective_leverage_btc: float = Field(5.0, le=10.0)
    min_free_margin_pct: float = Field(70.0, ge=50.0, le=95.0)
    risk_per_trade_pct: float = Field(1.0, ge=0.25, le=1.5)


class LeverageSizingResult(BaseModel):
    allowed: bool
    status: str  # "OK" | "MARGIN_BLOCKED" | "LIQUIDATION_TOO_CLOSE" | "MIN_LOT_EXCEEDS_RISK"
    warning: str | None = None
    equity_usd: float
    risk_usd: float
    actual_risk_pct: float
    units: float
    lots: float
    notional_usd: float
    required_margin_usd: float
    free_margin_pct: float
    effective_leverage: float
    liquidation_distance_multiple: float


class CandlestickSignal(BaseModel):
    pattern: Literal["NONE", "PIN_BAR", "ENGULFING_VOL", "DISPLACEMENT_FVG", "IB_BREAKOUT"]
    direction: Literal[1, -1, 0]
    at_key_level: bool
    key_level_type: str | None = None  # "VWAP", "PDH_PDL", "ASIAN_HL", "ORDER_BLOCK", "EMA20_SWING"
    rvol: float
    wick_ratio: float
    confidence_points: float = Field(..., ge=0.0, le=20.0)


class SLRecoveryAction(BaseModel):
    triggered_by_trade_id: int
    recovery_type: Literal["NONE", "SECOND_CHANCE_SWEEP", "STRUCTURAL_FLIP"]
    direction: Literal[1, -1, 0]
    risk_multiplier: float = Field(0.75, ge=0.0, le=0.75)  # Anti-Martingale hard cap <= 0.75x
    new_sl_price: float
    reason: str

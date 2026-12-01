export type AssetSymbol = "XAU/USD" | "BTC/USDT";

export type SignalDirection =
  | "STRONG_BUY"
  | "BUY"
  | "NEUTRAL"
  | "SELL"
  | "STRONG_SELL";

export type FeedHealthStatus =
  | "LIVE_VERIFIED"
  | "DELAYED_FEED"
  | "SIMULATED_FALLBACK"
  | "STALE_ERROR";

export type EntryState =
  | "NOT_OPEN"
  | "WAITING_CLOSE"
  | "TRIGGERED"
  | "EXPIRED"
  | "BLACKOUT";

export interface FactorBreakdown {
  trend_score: number;
  smc_score: number;
  fundamental_score: number;
  orderflow_score: number;
  momentum_score: number;
  kronos_score: number;
  news_score: number;
}

export interface SMCStructure {
  bias: string;
  last_event: string | null;
  weak_high: number | null;
  strong_low: number | null;
  nearest_ob_zone: [number, number] | null;
  eqh_levels: number[];
  eql_levels: number[];
  smc_score: number;
}

export interface TimeMachineOdds {
  iterations: number;
  seed: number;
  horizon_bars: number;
  prob_tp1_first: number;
  prob_sl_first: number;
  prob_still_open: number;
  expected_r: number;
  verdict: string;
}

export interface RiskFirewallResult {
  passed: boolean;
  failed_rules: string[];
  daily_pnl_pct: number;
  trades_today: number;
  cooldown_remaining_min: number;
  entry_state: EntryState;
  orb_signal: string | null;
}

export interface RiskPlan {
  entry_price: number;
  stop_loss: number;
  take_profit_1: number;
  take_profit_2: number;
  trailing_stop_rule: string;
  atr_14: number;
  risk_reward_ratio: number;
  suggested_risk_pct: number;
  suggested_position_qty: number;
  tp1_allocation_pct: number;
  tp2_allocation_pct: number;
  tp3_trailing_pct: number;
  correlation_penalty_applied: boolean;
}

export interface AgentSynthesis {
  bull_thesis: string[];
  bear_thesis: string[];
  key_invalidation_level: number;
  macro_regime_summary: string;
  confidence_adjustment: number;
}

export interface CompositeSignal {
  signal_id: string;
  timestamp_utc: string;
  asset: AssetSymbol;
  timeframe: string;
  direction: SignalDirection;
  composite_score: number;
  htf_bias: number;
  session_tag: string;
  feed_health: FeedHealthStatus;
  feed_source: string;
  feed_warning: string | null;
  execution_allowed: boolean;
  entry_state: EntryState;
  blackout_active: boolean;
  blackout_reason: string | null;
  factors: FactorBreakdown;
  smc: SMCStructure | null;
  risk_plan: RiskPlan | null;
  timemachine: TimeMachineOdds | null;
  firewall: RiskFirewallResult | null;
  agent_synthesis: AgentSynthesis | null;
  source_timestamps: Record<string, string>;
}

export interface ChartOverlayBar {
  timestamp_utc: string;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
  ema_50: number | null;
  ema_200: number | null;
  supertrend: number | null;
  supertrend_dir: number;
  vwap: number | null;
}

export interface MacroOnChainContext {
  timestamp_utc: string;
  real_yield_10y: number;
  real_yield_delta_20d: number;
  dxy_broad_index: number;
  dxy_roc_20d: number;
  fed_funds_rate: number;
  yield_curve_10y2y: number;
  cme_fedwatch_cut_prob_pct: number;
  gold_silver_ratio: number;
  cpi_yoy: number;
  core_pce_yoy: number;
  breakeven_10y: number;
  cftc_gold_net_long: number;
  cftc_gold_percentile_52w: number;
  us_net_liquidity_bn: number;
  us_net_liquidity_roc_28d: number;
  btc_etf_5d_netflow_musd: number;
  btc_etf_zscore: number;
  btc_mvrv_zscore: number;
  btc_exchange_netflow_7d_btc: number;
  btc_funding_rate: number;
  btc_funding_zscore_30d: number;
  btc_open_interest_usd: number;
  btc_coinbase_premium_bps: number;
  btc_perp_annualized_basis_pct: number;
  xau_btc_rolling_corr_30d: number;
  hrp_weights: Record<string, number>;
  portfolio_cvar_95: number;
}

export interface ScoredNewsItem {
  event_id: string;
  published_utc: string;
  asset: AssetSymbol;
  source: string;
  source_weight: number;
  headline: string;
  url: string | null;
  tags: string[];
  is_live_source: boolean;
  prob_positive: number;
  prob_negative: number;
  prob_neutral: number;
  sentiment_score: number;
}

export interface MacroCalendarEvent {
  event_id: string;
  name: string;
  currency: string;
  impact: string;
  scheduled_utc: string;
  blackout_start_utc: string;
  blackout_end_utc: string;
  is_active_now: boolean;
}

export interface BacktestSummary {
  asset: AssetSymbol;
  timeframe: string;
  bars_evaluated: number;
  total_trades: number;
  sample_status: string;
  round_trip_cost_bps: number;
  win_rate: number;
  profit_factor: number;
  sharpe_ratio: number | null;
  sortino_ratio: number | null;
  max_drawdown_pct: number;
  total_return_pct: number;
  rank_ic: number;
  icir: number;
  zero_lookahead_verified: boolean;
}

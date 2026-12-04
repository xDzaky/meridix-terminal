-- MERIDIX Supabase PostgreSQL 16 + Strict Row-Level Security (RLS) Migration
-- Builder Fee Wallet: 0xdefBde7C8Fbf4b48f940566Cb5fC262347Fa089F

CREATE TABLE IF NOT EXISTS profiles (
  id UUID PRIMARY KEY REFERENCES auth.users(id) ON DELETE CASCADE,
  email TEXT UNIQUE,
  wallet_address TEXT UNIQUE,
  role TEXT NOT NULL DEFAULT 'TRADER_FREE' CHECK (role IN ('SUPER_ADMIN', 'TRADER_PRO', 'TRADER_FREE')),
  telegram_chat_id TEXT,
  created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS user_wallet_connections (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id UUID NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
  network TEXT NOT NULL DEFAULT 'HYPERLIQUID_TESTNET' CHECK (network IN ('HYPERLIQUID_TESTNET', 'HYPERLIQUID_MAINNET')),
  user_main_address TEXT NOT NULL,
  agent_public_address TEXT NOT NULL,
  encrypted_agent_private_key TEXT NOT NULL,
  builder_fee_approved BOOLEAN DEFAULT FALSE,
  approved_max_fee_bps INT DEFAULT 50,
  is_active BOOLEAN DEFAULT TRUE,
  created_at TIMESTAMPTZ DEFAULT NOW(),
  UNIQUE(user_id, network)
);

CREATE TABLE IF NOT EXISTS user_bot_configs (
  user_id UUID PRIMARY KEY REFERENCES profiles(id) ON DELETE CASCADE,
  bot_enabled BOOLEAN DEFAULT FALSE,
  strategy_mode TEXT DEFAULT 'V21_DUAL_MODE_2027' CHECK (strategy_mode IN ('V21_DUAL_MODE_2027', 'V19_SOVEREIGN_2027', 'V12_SNIPER', 'V10_TREND_SMC')),
  enabled_assets TEXT[] DEFAULT ARRAY['BTC/USDT', 'XAU/USD', 'ETH/USDT'],
  risk_per_trade_pct NUMERIC(4,2) DEFAULT 5.00 CHECK (risk_per_trade_pct BETWEEN 0.25 AND 18.00),
  max_leverage INT DEFAULT 10 CHECK (max_leverage BETWEEN 1 AND 20),
  daily_loss_limit_pct NUMERIC(4,2) DEFAULT 5.00,
  updated_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS master_signals (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  asset TEXT NOT NULL,
  timeframe TEXT NOT NULL,
  side TEXT NOT NULL CHECK (side IN ('LONG', 'SHORT')),
  strategy_mode TEXT NOT NULL,
  entry_price NUMERIC NOT NULL,
  sl_price NUMERIC NOT NULL,
  tp1_price NUMERIC NOT NULL,
  tp2_price NUMERIC NOT NULL,
  evidence_dossier JSONB NOT NULL,
  created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS user_positions (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id UUID NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
  signal_id UUID REFERENCES master_signals(id),
  asset TEXT NOT NULL,
  side TEXT NOT NULL,
  state TEXT NOT NULL DEFAULT 'OPEN_INITIAL',
  entry_price NUMERIC NOT NULL,
  current_sl NUMERIC NOT NULL,
  qty_initial NUMERIC NOT NULL,
  qty_remaining NUMERIC NOT NULL,
  realized_pnl_usd NUMERIC DEFAULT 0,
  builder_fee_paid_usd NUMERIC DEFAULT 0,
  exit_reason TEXT,
  autopsy_json JSONB,
  opened_at TIMESTAMPTZ DEFAULT NOW(),
  closed_at TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS platform_controls (
  key TEXT PRIMARY KEY,
  value_json JSONB NOT NULL,
  updated_at TIMESTAMPTZ DEFAULT NOW()
);

ALTER TABLE profiles ENABLE ROW LEVEL SECURITY;
ALTER TABLE user_wallet_connections ENABLE ROW LEVEL SECURITY;
ALTER TABLE user_bot_configs ENABLE ROW LEVEL SECURITY;
ALTER TABLE master_signals ENABLE ROW LEVEL SECURITY;
ALTER TABLE user_positions ENABLE ROW LEVEL SECURITY;
ALTER TABLE platform_controls ENABLE ROW LEVEL SECURITY;

CREATE POLICY "Users read own profile" ON profiles FOR SELECT USING ((select auth.uid()) = id);
CREATE POLICY "Users manage own wallet" ON user_wallet_connections FOR ALL USING ((select auth.uid()) = user_id);
CREATE POLICY "Users manage own bot config" ON user_bot_configs FOR ALL USING ((select auth.uid()) = user_id);
CREATE POLICY "Authenticated users read master signals" ON master_signals FOR SELECT TO authenticated USING (true);
CREATE POLICY "Users read own positions" ON user_positions FOR SELECT USING ((select auth.uid()) = user_id);

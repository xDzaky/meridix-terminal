-- MERIDIX Sprint 1 & 2 Migration: Hybrid Billing (subscriptions, revenue_ledger) + Hyperliquid Perps columns
-- Builder Fee Wallet: 0xdefBde7C8Fbf4b48f940566Cb5fC262347Fa089F

CREATE TABLE IF NOT EXISTS subscriptions (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id UUID NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
  plan_code TEXT NOT NULL DEFAULT 'FREE' CHECK (plan_code IN ('FREE', 'PRO_MONTHLY')),
  status TEXT NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'EXPIRED', 'CANCELLED')),
  provider TEXT NOT NULL DEFAULT 'ADMIN_TESTNET' CHECK (provider IN ('ADMIN_TESTNET', 'MIDTRANS', 'STRIPE', 'CRYPTO_USDC')),
  amount_usd NUMERIC(10,2) NOT NULL DEFAULT 0.00,
  current_period_start TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  current_period_end TIMESTAMPTZ NOT NULL DEFAULT (NOW() + INTERVAL '30 days'),
  created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS revenue_ledger (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id UUID REFERENCES profiles(id) ON DELETE SET NULL,
  source TEXT NOT NULL CHECK (source IN ('SUBSCRIPTION', 'BUILDER_FEE')),
  amount_usd NUMERIC(12,4) NOT NULL DEFAULT 0,
  tx_hash_or_invoice TEXT,
  recorded_at TIMESTAMPTZ DEFAULT NOW()
);

ALTER TABLE master_signals ADD COLUMN IF NOT EXISTS hl_symbol TEXT DEFAULT 'BTC';
ALTER TABLE user_positions ADD COLUMN IF NOT EXISTS hl_symbol TEXT DEFAULT 'BTC';
ALTER TABLE user_positions ADD COLUMN IF NOT EXISTS cloid TEXT UNIQUE;
ALTER TABLE user_positions ADD COLUMN IF NOT EXISTS accumulated_funding_usd NUMERIC(12,4) DEFAULT 0;

ALTER TABLE subscriptions ENABLE ROW LEVEL SECURITY;
ALTER TABLE revenue_ledger ENABLE ROW LEVEL SECURITY;

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_policies WHERE tablename = 'subscriptions' AND policyname = 'Users read own subscriptions'
  ) THEN
    CREATE POLICY "Users read own subscriptions" ON subscriptions
      FOR SELECT USING ((select auth.uid()) = user_id);
  END IF;
END $$;

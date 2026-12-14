-- =============================================================================
-- ClueKit AI - Payment Orders & Credit Transactions Migration
-- Run this in your Supabase SQL Editor (targets existing public.profile table)
-- =============================================================================

CREATE TABLE IF NOT EXISTS public.payment_orders (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES public.profile(id) ON DELETE CASCADE,
    gateway_order_id TEXT NOT NULL UNIQUE,
    gateway_payment_id TEXT,
    minutes_requested INTEGER NOT NULL CHECK (minutes_requested > 0),
    amount_inr NUMERIC(10, 2) NOT NULL CHECK (amount_inr > 0),
    status TEXT NOT NULL DEFAULT 'CREATED' CHECK (status IN ('CREATED', 'PENDING', 'VERIFIED', 'FAILED', 'REFUNDED')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_payment_orders_user_id ON public.payment_orders(user_id);
CREATE INDEX IF NOT EXISTS idx_payment_orders_gateway_order_id ON public.payment_orders(gateway_order_id);
CREATE INDEX IF NOT EXISTS idx_payment_orders_created_at ON public.payment_orders(created_at DESC);

CREATE TABLE IF NOT EXISTS public.credit_transactions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES public.profile(id) ON DELETE CASCADE,
    amount_seconds INTEGER NOT NULL,
    transaction_type TEXT NOT NULL CHECK (transaction_type IN ('purchase', 'usage', 'refund', 'bonus', 'admin_adjustment')),
    reference_id TEXT,
    description TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_credit_transactions_user_id ON public.credit_transactions(user_id);
CREATE INDEX IF NOT EXISTS idx_credit_transactions_created_at ON public.credit_transactions(created_at DESC);

ALTER TABLE public.payment_orders ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.credit_transactions ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS "Users can read own payment orders" ON public.payment_orders;
CREATE POLICY "Users can read own payment orders" ON public.payment_orders
    FOR SELECT USING (auth.uid() = user_id);

DROP POLICY IF EXISTS "Users can read own credit transactions" ON public.credit_transactions;
CREATE POLICY "Users can read own credit transactions" ON public.credit_transactions
    FOR SELECT USING (auth.uid() = user_id);

-- Grant table privileges to Supabase roles (required for SQL-created tables)
GRANT USAGE ON SCHEMA public TO postgres, anon, authenticated, service_role;
GRANT ALL ON TABLE public.payment_orders TO postgres, service_role;
GRANT SELECT ON TABLE public.payment_orders TO authenticated;
GRANT ALL ON TABLE public.credit_transactions TO postgres, service_role;
GRANT SELECT ON TABLE public.credit_transactions TO authenticated;

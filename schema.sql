-- =============================================================================
-- ClueKit AI - Supabase Database Schema & Setup
-- Execute this SQL script in your Supabase SQL Editor
-- =============================================================================

-- Enable UUID Extension
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";

-- 1. Profiles Table (Extends Supabase auth.users)
-- credits represents REMAINING INTERVIEW SECONDS
CREATE TABLE IF NOT EXISTS public.profiles (
    id UUID PRIMARY KEY REFERENCES auth.users(id) ON DELETE CASCADE,
    email TEXT NOT NULL,
    name TEXT,
    credits INTEGER NOT NULL DEFAULT 5 CHECK (credits >= 0),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Index for fast lookup by user ID
CREATE INDEX IF NOT EXISTS idx_profiles_id ON public.profiles(id);

-- 2. Credit Transactions History Log
CREATE TABLE IF NOT EXISTS public.credit_transactions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES public.profiles(id) ON DELETE CASCADE,
    amount_seconds INTEGER NOT NULL, -- Positive for purchase/bonus/refund, negative for usage
    transaction_type TEXT NOT NULL CHECK (transaction_type IN ('purchase', 'usage', 'refund', 'bonus', 'admin_adjustment')),
    reference_id TEXT, -- Session ID or Payment ID
    description TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_credit_transactions_user_id ON public.credit_transactions(user_id);
CREATE INDEX IF NOT EXISTS idx_credit_transactions_created_at ON public.credit_transactions(created_at DESC);

-- 3. Automatic Profile Creation Trigger on Supabase Auth Signup
CREATE OR REPLACE FUNCTION public.handle_new_user()
RETURNS trigger AS $$
BEGIN
  INSERT INTO public.profiles (id, email, name, credits)
  VALUES (
    new.id,
    new.email,
    COALESCE(new.raw_user_meta_data->>'full_name', new.raw_user_meta_data->>'name', split_part(new.email, '@', 1)),
    5
  )
  ON CONFLICT (id) DO UPDATE SET
    email = EXCLUDED.email,
    name = COALESCE(EXCLUDED.name, profiles.name),
    updated_at = now();

  RETURN new;
END;
$$ LANGUAGE plpgsql SECURITY DEFINER;

DROP TRIGGER IF EXISTS on_auth_user_created ON auth.users;
CREATE TRIGGER on_auth_user_created
  AFTER INSERT ON auth.users
  FOR EACH ROW EXECUTE PROCEDURE public.handle_new_user();

-- 4. Stored Procedure for Atomic Credit Deduction
CREATE OR REPLACE FUNCTION public.deduct_user_credits(
    p_user_id UUID,
    p_used_seconds INTEGER,
    p_reference_id TEXT DEFAULT NULL,
    p_description TEXT DEFAULT 'Interview session usage'
)
RETURNS TABLE (
    success BOOLEAN,
    deducted_seconds INTEGER,
    remaining_seconds INTEGER
) AS $$
DECLARE
    v_current_credits INTEGER;
    v_actual_deduction INTEGER;
    v_new_credits INTEGER;
BEGIN
    -- Lock row for update to ensure atomic deduction
    SELECT credits INTO v_current_credits
    FROM public.profiles
    WHERE id = p_user_id
    FOR UPDATE;

    IF NOT FOUND THEN
        RETURN QUERY SELECT false, 0, 0;
        RETURN;
    END IF;

    -- Calculate actual deduction (cannot deduct more than current balance)
    v_actual_deduction := LEAST(v_current_credits, p_used_seconds);
    v_new_credits := GREATEST(0, v_current_credits - v_actual_deduction);

    -- Update balance
    UPDATE public.profiles
    SET credits = v_new_credits,
        updated_at = now()
    WHERE id = p_user_id;

    -- Log transaction
    IF v_actual_deduction > 0 THEN
        INSERT INTO public.credit_transactions (
            user_id,
            amount_seconds,
            transaction_type,
            reference_id,
            description
        ) VALUES (
            p_user_id,
            -v_actual_deduction,
            'usage',
            p_reference_id,
            p_description
        );
    END IF;

    RETURN QUERY SELECT true, v_actual_deduction, v_new_credits;
END;
$$ LANGUAGE plpgsql SECURITY DEFINER;

-- 5. Row Level Security (RLS)
ALTER TABLE public.profiles ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.credit_transactions ENABLE ROW LEVEL SECURITY;

-- Profiles Policies
DROP POLICY IF EXISTS "Users can read own profile" ON public.profiles;
CREATE POLICY "Users can read own profile" ON public.profiles
    FOR SELECT USING (auth.uid() = id);

DROP POLICY IF EXISTS "Users can update own profile name" ON public.profiles;
CREATE POLICY "Users can update own profile name" ON public.profiles
    FOR UPDATE USING (auth.uid() = id)
    WITH CHECK (auth.uid() = id);

-- Credit Transactions Policies (Read-only for users, writes managed by backend via service role)
DROP POLICY IF EXISTS "Users can read own credit transactions" ON public.credit_transactions;
CREATE POLICY "Users can read own credit transactions" ON public.credit_transactions
    FOR SELECT USING (auth.uid() = user_id);

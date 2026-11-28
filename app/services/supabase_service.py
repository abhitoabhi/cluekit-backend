from typing import Optional, Dict, Any
from supabase import create_client, Client
from app.core.config import settings

_supabase_client: Optional[Client] = None
_in_memory_db: Dict[str, Dict[str, Any]] = {
    "profiles": {},
    "credit_transactions": []
}


def get_supabase_client(access_token: Optional[str] = None) -> Optional[Client]:
    """
    Returns the initialized Supabase client using the service role key.
    The service role key bypasses RLS entirely - no per-request token needed.
    access_token param kept for API compatibility but is no longer used for DB auth.
    """
    global _supabase_client

    url = settings.SUPABASE_URL
    key = settings.effective_supabase_key

    if url and key and "supabase.co" in url and key != "your-supabase-service-role-key":
        try:
            if _supabase_client is None:
                _supabase_client = create_client(url, key)
            return _supabase_client
        except Exception as e:
            print(f"[WARN] Failed to initialize Supabase client: {e}")
            return None
    return None


class SupabaseService:
    """
    Service layer for all Supabase interactions.
    Table: public.profile
    Columns: id (UUID PK), email (TEXT), name (TEXT), credits (INTEGER = seconds), created_at (TIMESTAMPTZ)
    """

    @staticmethod
    def get_profile(user_id: str, access_token: Optional[str] = None, email: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """
        Fetches user profile from public.profiles by user id (primary key).
        Falls back to email lookup if id lookup fails.
        """
        client = get_supabase_client(access_token)
        if client:
            # Primary lookup: by id
            try:
                res = client.table("profile").select("*").eq("id", user_id).execute()
                if res.data and len(res.data) > 0:
                    return res.data[0]
            except Exception as e:
                print(f"[SupabaseService] get_profile by id failed: {e}")

            # Fallback lookup: by email
            if email:
                try:
                    res = client.table("profile").select("*").eq("email", email).execute()
                    if res.data and len(res.data) > 0:
                        return res.data[0]
                except Exception as e:
                    print(f"[SupabaseService] get_profile by email failed: {e}")

        # In-memory fallback (for testing/local development)
        return _in_memory_db["profiles"].get(user_id)

    @staticmethod
    def ensure_profile(user_id: str, email: Optional[str] = None, name: Optional[str] = None, initial_credits: int = 0, access_token: Optional[str] = None) -> Dict[str, Any]:
        """
        Ensures a profile row exists for the user in public.profiles.
        Schema: id, email, name, credits (seconds), created_at
        """
        profile = SupabaseService.get_profile(user_id, access_token=access_token, email=email)
        if profile:
            return profile

        new_profile = {
            "id": user_id,
            "email": email or f"{user_id}@cluekit.ai",
            "name": name or "User",
            "credits": initial_credits,  # stored as seconds in the DB
        }

        client = get_supabase_client(access_token)
        if client:
            try:
                res = client.table("profile").insert(new_profile).execute()
                if res.data and len(res.data) > 0:
                    return res.data[0]
            except Exception as e:
                print(f"[SupabaseService] ensure_profile insert failed: {e}")

        _in_memory_db["profiles"][user_id] = new_profile
        return new_profile

    @staticmethod
    def update_credits(user_id: str, new_credits_seconds: int, access_token: Optional[str] = None, email: Optional[str] = None) -> bool:
        """
        Updates the credits column (stored as seconds) in public.profiles for the given user.
        new_credits_seconds: integer value in seconds (e.g., 540 means 540 seconds = 9 minutes remaining)
        """
        print(f"[SupabaseService] update_credits: user={user_id} new_credits_seconds={new_credits_seconds}")
        client = get_supabase_client(access_token)
        if client:
            try:
                res = client.table("profile").update({"credits": new_credits_seconds}).eq("id", user_id).execute()
                print(f"[SupabaseService] update_credits result: data={res.data}")
                # data is a list; even [] means query ran (just 0 rows matched)
                # Check if at least 1 row was updated
                if res.data is not None and len(res.data) > 0:
                    print(f"[SupabaseService] update_credits SUCCESS: {len(res.data)} row(s) updated")
                    return True
                else:
                    print(f"[SupabaseService] update_credits: 0 rows updated by id, trying email fallback")
            except Exception as e:
                print(f"[SupabaseService] update_credits by id FAILED: {e}")

            # Fallback: update by email if id lookup updated 0 rows
            if email:
                try:
                    res = client.table("profile").update({"credits": new_credits_seconds}).eq("email", email).execute()
                    print(f"[SupabaseService] update_credits by email result: data={res.data}")
                    if res.data is not None and len(res.data) > 0:
                        print(f"[SupabaseService] update_credits by email SUCCESS")
                        return True
                except Exception as e:
                    print(f"[SupabaseService] update_credits by email FAILED: {e}")

        # In-memory fallback
        print(f"[SupabaseService] update_credits: using in-memory fallback for user={user_id}")
        if user_id in _in_memory_db["profiles"]:
            _in_memory_db["profiles"][user_id]["credits"] = new_credits_seconds
        else:
            _in_memory_db["profiles"][user_id] = {"id": user_id, "credits": new_credits_seconds}
        return True


    @staticmethod
    def record_transaction(
        user_id: str,
        amount_seconds: int,
        transaction_type: str,
        reference_id: Optional[str] = None,
        description: Optional[str] = None,
        access_token: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Inserts a record in credit_transactions table (best-effort, non-critical).
        """
        tx = {
            "user_id": user_id,
            "amount_seconds": amount_seconds,
            "transaction_type": transaction_type,
            "reference_id": reference_id,
            "description": description
        }
        client = get_supabase_client(access_token)
        if client:
            try:
                res = client.table("credit_transactions").insert(tx).execute()
                if res.data and len(res.data) > 0:
                    return res.data[0]
            except Exception as e:
                # Non-critical: log but don't fail
                print(f"[SupabaseService] record_transaction failed (non-critical): {e}")

        _in_memory_db["credit_transactions"].append(tx)
        return tx

from supabase import create_client, Client
from app.core.config import settings

_supabase_admin_client: Client = None

def get_supabase_admin() -> Client:
    """
    Returns a singleton Supabase admin client initialized with service role key.
    Allows backend to perform privileged DB operations (bypassing RLS where necessary).
    """
    global _supabase_admin_client
    if _supabase_admin_client is None:
        _supabase_admin_client = create_client(
            settings.SUPABASE_URL,
            settings.effective_supabase_key
        )
    return _supabase_admin_client

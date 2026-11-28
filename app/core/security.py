# ──────────────────────────────────────────────────────────────────────────────
# security.py - DEPRECATED: use app.core.auth instead.
# This module re-exports auth symbols for backward compatibility only.
# ──────────────────────────────────────────────────────────────────────────────
from app.core.auth import (
    decode_supabase_jwt,
    get_current_user,
    verify_ws_token,
    AuthError,
    security_bearer,
)

__all__ = [
    "decode_supabase_jwt",
    "get_current_user",
    "verify_ws_token",
    "AuthError",
    "security_bearer",
]

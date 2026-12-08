import asyncio
import math
from typing import Dict, Any, Tuple, Optional
from app.services.supabase_service import SupabaseService, get_supabase_client

# Lock per user to ensure in-memory and local concurrency safety
_user_locks: Dict[str, asyncio.Lock] = {}


def _get_user_lock(user_id: str) -> asyncio.Lock:
    if user_id not in _user_locks:
        _user_locks[user_id] = asyncio.Lock()
    return _user_locks[user_id]


def extract_credits_from_dict(row: Optional[Dict[str, Any]]) -> Tuple[int, float]:
    """
    Extracts (remaining_seconds, remaining_minutes) from a profile row.

    DB schema: public.profile
      - credits (INTEGER): stored as whole minutes (e.g., 8 = 8 minutes = 480 seconds)

    Returns:
        (remaining_seconds: int, remaining_minutes: float)
    """
    if not row or not isinstance(row, dict):
        return 0, 0.0

    # Primary: read from 'credits' column (stored as minutes in DB)
    if "credits" in row and row["credits"] is not None:
        try:
            minutes = float(row["credits"])
            if minutes >= 0:
                seconds = int(minutes * 60)
                return seconds, minutes
        except (ValueError, TypeError):
            pass

    return 0, 0.0


def seconds_to_minutes(seconds: int) -> int:
    """
    Converts seconds to whole minutes (floor), ready to write back to DB.
    e.g., 479 seconds -> 7 minutes
    """
    return max(0, seconds // 60)


class CreditService:
    @staticmethod
    def get_user_balance(user_id: str, access_token: Optional[str] = None, email: Optional[str] = None, user_metadata: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """
        Fetches current credit balance for a given user from the profile table.
        Returns seconds and minutes for internal use.
        """
        # Fetch profile from DB
        profile = SupabaseService.get_profile(user_id, access_token=access_token, email=email)
        if not profile:
            profile = SupabaseService.ensure_profile(user_id, access_token=access_token, email=email, initial_credits=5)

        remaining_seconds, remaining_minutes = extract_credits_from_dict(profile)

        return {
            "user_id": user_id,
            "remaining_seconds": remaining_seconds,
            "remaining_minutes": remaining_minutes
        }

    @staticmethod
    async def add_credits(
        user_id: str,
        amount_minutes: int,
        transaction_type: str = "purchase",
        reference_id: Optional[str] = None,
        description: Optional[str] = None,
        access_token: Optional[str] = None,
        email: Optional[str] = None
    ) -> Tuple[int, float]:
        """
        Adds purchased/bonus interview minutes to user balance.
        amount_minutes: whole minutes to add (e.g., 10 = 10 minutes)
        Returns (new_remaining_seconds, new_remaining_minutes)
        """
        if amount_minutes <= 0:
            bal = CreditService.get_user_balance(user_id, access_token=access_token, email=email)
            return bal["remaining_seconds"], bal["remaining_minutes"]

        async with _get_user_lock(user_id):
            current = CreditService.get_user_balance(user_id, access_token=access_token, email=email)
            current_seconds = current["remaining_seconds"]
            amount_seconds = amount_minutes * 60

            new_seconds = current_seconds + amount_seconds
            new_minutes = seconds_to_minutes(new_seconds)

            # Write minutes back to DB (credits column stores minutes)
            SupabaseService.update_credits(user_id, new_minutes, access_token=access_token, email=email)

            # Best-effort transaction log
            SupabaseService.record_transaction(
                user_id=user_id,
                amount_seconds=amount_seconds,
                transaction_type=transaction_type,
                reference_id=reference_id,
                description=description or f"Added {amount_minutes} minutes",
                access_token=access_token
            )

            return new_seconds, float(new_minutes)

    @staticmethod
    async def deduct_credits(
        user_id: str,
        seconds_to_deduct: int,
        reference_id: Optional[str] = None,
        description: str = "Interview session usage",
        access_token: Optional[str] = None,
        email: Optional[str] = None
    ) -> Tuple[int, float]:
        """
        Atomically deducts consumed interview seconds from user balance.
        Never allows balance to drop below zero.
        Converts result back to minutes before writing to DB.
        Returns (new_remaining_seconds, new_remaining_minutes)
        """
        if seconds_to_deduct <= 0:
            bal = CreditService.get_user_balance(user_id, access_token=access_token, email=email)
            return bal["remaining_seconds"], bal["remaining_minutes"]

        async with _get_user_lock(user_id):
            current = CreditService.get_user_balance(user_id, access_token=access_token, email=email)
            current_seconds = current["remaining_seconds"]
            actual_deduction = min(current_seconds, seconds_to_deduct)
            new_seconds = max(0, current_seconds - seconds_to_deduct)

            # Convert seconds -> minutes for DB write (credits column stores minutes)
            new_minutes = seconds_to_minutes(new_seconds)
            SupabaseService.update_credits(user_id, new_minutes, access_token=access_token, email=email)

            # Best-effort audit log
            if actual_deduction > 0:
                SupabaseService.record_transaction(
                    user_id=user_id,
                    amount_seconds=-actual_deduction,
                    transaction_type="usage",
                    reference_id=reference_id,
                    description=description,
                    access_token=access_token
                )

            remaining_minutes = round(new_seconds / 60.0, 2)
            return new_seconds, remaining_minutes

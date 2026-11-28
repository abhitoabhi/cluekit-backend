from datetime import datetime, timezone, timedelta
from typing import Dict, Any, Optional
from fastapi import HTTPException, status
from app.core.database import get_supabase_admin
from app.core.config import settings
from app.services.credit_service import CreditService


class SessionService:
    @staticmethod
    def start_session(user_id: str, context_id: Optional[str] = None) -> Dict[str, Any]:
        """
        Starts a new usage session. Checks user balance first.
        Rejects with HTTP 402 if user balance is <= 0.
        """
        balance = CreditService.get_user_balance(user_id)
        if balance["remaining_seconds"] <= 0:
            raise HTTPException(
                status_code=status.HTTP_402_PAYMENT_REQUIRED,
                detail="Insufficient credit balance to start session. Please purchase minutes."
            )

        supabase = get_supabase_admin()
        now_iso = datetime.now(timezone.utc).isoformat()

        session_data = {
            "user_id": user_id,
            "context_id": context_id,
            "status": "ACTIVE",
            "started_at": now_iso,
            "last_heartbeat_at": now_iso,
            "seconds_consumed": 0,
            "credits_deducted_seconds": 0
        }

        res = supabase.table("usage_sessions").insert(session_data).execute()
        created_session = res.data[0]

        return {
            "session_id": created_session["id"],
            "status": "ACTIVE",
            "balance_seconds": balance["remaining_seconds"],
            "balance_minutes": balance["remaining_minutes"],
            "started_at": created_session["started_at"]
        }

    @staticmethod
    def process_heartbeat(user_id: str, session_id: str) -> Dict[str, Any]:
        """
        Updates session heartbeat. Calculates elapsed time and verifies remaining user balance.
        If balance drops to 0, returns status='INSUFFICIENT_CREDITS'.
        """
        supabase = get_supabase_admin()
        res = supabase.table("usage_sessions").select("*").eq("id", session_id).eq("user_id", user_id).execute()

        if not res.data:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Active usage session not found."
            )

        sess = res.data[0]
        if sess["status"] != "ACTIVE":
            return {
                "session_id": session_id,
                "status": sess["status"],
                "remaining_seconds": 0,
                "remaining_minutes": 0.0,
                "consumed_seconds": sess.get("seconds_consumed", 0),
                "message": f"Session is no longer active (Status: {sess['status']})"
            }

        now_utc = datetime.now(timezone.utc)
        started_at = datetime.fromisoformat(sess["started_at"].replace("Z", "+00:00"))
        consumed_seconds = max(0, int((now_utc - started_at).total_seconds()))

        # Fetch current credit balance
        balance = CreditService.get_user_balance(user_id)
        
        # Check if user has run out of credits
        if balance["remaining_seconds"] <= 0:
            # Terminate session due to zero balance
            supabase.table("usage_sessions").update({
                "status": "INSUFFICIENT_CREDITS",
                "last_heartbeat_at": now_utc.isoformat(),
                "ended_at": now_utc.isoformat(),
                "seconds_consumed": consumed_seconds
            }).eq("id", session_id).execute()

            return {
                "session_id": session_id,
                "status": "INSUFFICIENT_CREDITS",
                "remaining_seconds": 0,
                "remaining_minutes": 0.0,
                "consumed_seconds": consumed_seconds,
                "message": "Credit balance exhausted. Session terminated."
            }

        # Update session last_heartbeat_at
        supabase.table("usage_sessions").update({
            "last_heartbeat_at": now_utc.isoformat(),
            "seconds_consumed": consumed_seconds
        }).eq("id", session_id).execute()

        return {
            "session_id": session_id,
            "status": "ACTIVE",
            "remaining_seconds": balance["remaining_seconds"],
            "remaining_minutes": balance["remaining_minutes"],
            "consumed_seconds": consumed_seconds,
            "message": "Heartbeat updated successfully"
        }

    @staticmethod
    async def end_session(user_id: str, session_id: str) -> Dict[str, Any]:
        """
        Gracefully terminates an active session. Calculates final consumed seconds,
        deducts credits, and sets status='COMPLETED'.
        """
        supabase = get_supabase_admin()
        res = supabase.table("usage_sessions").select("*").eq("id", session_id).eq("user_id", user_id).execute()

        if not res.data:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Session not found."
            )

        sess = res.data[0]
        now_utc = datetime.now(timezone.utc)
        
        if sess["status"] == "COMPLETED":
            balance = CreditService.get_user_balance(user_id)
            return {
                "session_id": session_id,
                "status": "COMPLETED",
                "total_consumed_seconds": sess.get("seconds_consumed", 0),
                "credits_deducted_seconds": sess.get("credits_deducted_seconds", 0),
                "remaining_balance_seconds": balance["remaining_seconds"],
                "ended_at": sess["ended_at"] or now_utc.isoformat()
            }

        started_at = datetime.fromisoformat(sess["started_at"].replace("Z", "+00:00"))
        total_seconds = max(1, int((now_utc - started_at).total_seconds()))

        # Deduct credits for time consumed (async)
        new_balance_sec, _ = await CreditService.deduct_credits(
            user_id=user_id,
            seconds_to_deduct=total_seconds,
            reference_id=session_id,
            description=f"Completed session usage ({total_seconds} seconds)"
        )

        supabase.table("usage_sessions").update({
            "status": "COMPLETED",
            "ended_at": now_utc.isoformat(),
            "seconds_consumed": total_seconds,
            "credits_deducted_seconds": total_seconds
        }).eq("id", session_id).execute()

        return {
            "session_id": session_id,
            "status": "COMPLETED",
            "total_consumed_seconds": total_seconds,
            "credits_deducted_seconds": total_seconds,
            "remaining_balance_seconds": new_balance_sec,
            "ended_at": now_utc.isoformat()
        }

    @staticmethod
    async def cleanup_stale_sessions():
        """
        Background cleanup worker: Finds active sessions where last_heartbeat_at
        is older than HEARTBEAT_TIMEOUT_SECONDS.
        Terminates them, deducts consumed seconds up to last_heartbeat_at,
        preventing overcharging when clients crash.
        """
        try:
            supabase = get_supabase_admin()
            cutoff_time = (datetime.now(timezone.utc) - timedelta(seconds=settings.HEARTBEAT_TIMEOUT_SECONDS)).isoformat()

            res = supabase.table("usage_sessions").select("*").eq("status", "ACTIVE").lt("last_heartbeat_at", cutoff_time).execute()

            if not res.data:
                return

            for sess in res.data:
                session_id = sess["id"]
                user_id = sess["user_id"]
                started_at = datetime.fromisoformat(sess["started_at"].replace("Z", "+00:00"))
                last_heartbeat = datetime.fromisoformat(sess["last_heartbeat_at"].replace("Z", "+00:00"))
                
                # Charge only up to last verified heartbeat timestamp
                consumed = max(0, int((last_heartbeat - started_at).total_seconds()))

                await CreditService.deduct_credits(
                    user_id=user_id,
                    seconds_to_deduct=consumed,
                    reference_id=session_id,
                    description=f"Auto-terminated crashed session (Last heartbeat at {sess['last_heartbeat_at']})"
                )

                supabase.table("usage_sessions").update({
                    "status": "TERMINATED_NO_HEARTBEAT",
                    "ended_at": sess["last_heartbeat_at"],
                    "seconds_consumed": consumed,
                    "credits_deducted_seconds": consumed
                }).eq("id", session_id).execute()
        except Exception as e:
            # Handle unconfigured placeholder SUPABASE_URL or network connection errors gracefully
            print(f"[SessionService] cleanup_stale_sessions error: {e}")

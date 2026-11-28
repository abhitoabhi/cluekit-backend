from typing import Dict, Any
from fastapi import APIRouter, Depends, HTTPException, status
from app.core.auth import get_current_user
from app.services.credit_service import CreditService
from app.models.schemas import CreditsResponse, TopupCreditsRequest, DeductCreditsRequest

router = APIRouter(prefix="/credits", tags=["Credits"])

# Allowed purchase packages: key = minutes user pays for (must match)
ALLOWED_PACKAGES_MINUTES = {30, 60, 120, 300}


@router.get("", response_model=CreditsResponse)
async def get_user_credits(current_user: Dict[str, Any] = Depends(get_current_user)):
    """
    Returns remaining interview seconds and minutes for the authenticated user.
    Strictly obtains user ID from Supabase JWT sub. Does not accept user_id from frontend.
    """
    user_id = current_user["user_id"]
    email = current_user.get("email")
    token = current_user.get("token")
    user_metadata = current_user.get("claims", {}).get("user_metadata")
    balance = CreditService.get_user_balance(user_id, access_token=token, email=email, user_metadata=user_metadata)
    print(f"[Credits GET] user={user_id} email={email} remaining_seconds={balance['remaining_seconds']} remaining_minutes={balance['remaining_minutes']}")
    return CreditsResponse(
        remaining_seconds=balance["remaining_seconds"],
        remaining_minutes=balance["remaining_minutes"]
    )


@router.post("/deduct", response_model=CreditsResponse)
async def deduct_user_credits(
    payload: DeductCreditsRequest,
    current_user: Dict[str, Any] = Depends(get_current_user)
):
    """
    Deducts interview time from the authenticated user's credit balance.
    Called by Electron when an interview session ends (reliable REST fallback).
    seconds_used: how many seconds the interview actually ran.
    """
    user_id = current_user["user_id"]
    email = current_user.get("email")
    token = current_user.get("token")
    seconds_used = payload.seconds_used
    session_id = payload.session_id or "direct-deduct"

    print(f"[Credits DEDUCT] user={user_id} email={email} seconds_used={seconds_used} session={session_id}")

    if seconds_used <= 0:
        # Nothing to deduct — just return current balance
        balance = CreditService.get_user_balance(user_id, access_token=token, email=email)
        return CreditsResponse(
            remaining_seconds=balance["remaining_seconds"],
            remaining_minutes=balance["remaining_minutes"]
        )

    remaining_seconds, remaining_minutes = await CreditService.deduct_credits(
        user_id=user_id,
        seconds_to_deduct=seconds_used,
        reference_id=session_id,
        description=f"Interview session ({seconds_used}s via REST)",
        access_token=token,
        email=email
    )

    print(f"[Credits DEDUCT] Done. user={user_id} new_remaining_seconds={remaining_seconds} new_remaining_minutes={remaining_minutes}")

    return CreditsResponse(
        remaining_seconds=remaining_seconds,
        remaining_minutes=remaining_minutes
    )


@router.post("/topup", response_model=CreditsResponse)
async def topup_credits(
    payload: TopupCreditsRequest,
    current_user: Dict[str, Any] = Depends(get_current_user)
):
    """
    Adds purchased credits to the authenticated user's account.
    Seconds added are strictly calculated on backend based on verified package minutes.
    """
    minutes = payload.package_minutes
    if minutes <= 0 or minutes not in ALLOWED_PACKAGES_MINUTES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid package: {minutes} minutes. Allowed packages: 30, 60, 120, 300 minutes."
        )

    user_id = current_user["user_id"]
    email = current_user.get("email")
    token = current_user.get("token")

    new_seconds, new_minutes = await CreditService.add_credits(
        user_id=user_id,
        amount_minutes=minutes,
        transaction_type="purchase",
        reference_id=payload.reference_id,
        description=f"Purchased {minutes} minute package",
        access_token=token,
        email=email
    )

    return CreditsResponse(
        remaining_seconds=new_seconds,
        remaining_minutes=new_minutes
    )

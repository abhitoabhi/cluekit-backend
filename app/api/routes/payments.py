import json
from typing import Dict, Any, List
from fastapi import APIRouter, Depends, HTTPException, Request, status

from app.core.auth import get_current_user
from app.core.config import settings
from app.models.schemas import (
    PaymentPackage,
    CreateOrderRequest,
    CreateOrderResponse,
    VerifyPaymentRequest,
    VerifyPaymentResponse,
    PaymentHistoryResponse,
    PaymentOrderItem,
)
from app.services.payment_service import PaymentService, _is_real_razorpay_configured

router = APIRouter(prefix="/payments", tags=["Payments"])


@router.get("/config")
async def get_public_payment_config() -> Dict[str, Any]:
    """
    Returns public client configuration needed by the web checkout page
    (Supabase URL/Anon key for web login, pricing, and gateway status).
    Never exposes secret keys.
    """
    return {
        "supabase_url": settings.SUPABASE_URL,
        "supabase_anon_key": settings.SUPABASE_ANON_KEY,
        "price_per_minute_inr": float(settings.PRICE_PER_MINUTE_INR or 10.0),
        "razorpay_configured": _is_real_razorpay_configured(),
        "environment": settings.ENVIRONMENT,
    }


@router.get("/packages", response_model=List[PaymentPackage])
async def list_payment_packages():
    """Returns available credit packages and pricing."""
    return PaymentService.get_packages()


@router.post("/create-order", response_model=CreateOrderResponse)
async def create_payment_order(
    payload: CreateOrderRequest,
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    """Creates a Razorpay (or dev-mode mock) order for the authenticated user."""
    user_id = current_user["user_id"]
    email = current_user.get("email")
    order = PaymentService.create_order(
        user_id=user_id,
        minutes=payload.package_minutes,
        email=email,
    )
    return CreateOrderResponse(
        order_id=order["order_id"],
        minutes_requested=order["minutes_requested"],
        amount_inr=order["amount_inr"],
        amount_paise=order["amount_paise"],
        currency=order["currency"],
        key_id=order["key_id"],
        is_mock=order["is_mock"],
        package_name=order["package_name"],
    )


@router.post("/verify", response_model=VerifyPaymentResponse)
async def verify_payment(
    payload: VerifyPaymentRequest,
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    """Verifies Razorpay payment signature and credits the user's account."""
    user_id = current_user["user_id"]
    email = current_user.get("email")
    result = await PaymentService.verify_payment(
        user_id=user_id,
        gateway_order_id=payload.razorpay_order_id,
        gateway_payment_id=payload.razorpay_payment_id,
        gateway_signature=payload.razorpay_signature,
        email=email,
    )
    return VerifyPaymentResponse(**result)


@router.get("/history", response_model=PaymentHistoryResponse)
async def get_payment_history(
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    """Returns the authenticated user's payment order history."""
    orders = PaymentService.get_user_orders(current_user["user_id"])
    return PaymentHistoryResponse(
        orders=[PaymentOrderItem(**o) for o in orders]
    )


@router.post("/webhook")
async def razorpay_webhook(request: Request):
    """
    Razorpay server-to-server webhook endpoint.
    Handles payment.captured / order.paid / payment.failed events reliably
    even if the user closes the browser before client-side /verify finishes.
    """
    raw_body = await request.body()
    signature = request.headers.get("X-Razorpay-Signature")

    if not PaymentService.verify_webhook_signature(raw_body, signature):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid Razorpay webhook signature."
        )

    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid JSON payload."
        )

    result = await PaymentService.handle_webhook(payload)
    return result

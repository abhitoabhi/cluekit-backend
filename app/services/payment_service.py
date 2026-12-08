import asyncio
import hmac
import hashlib
import uuid
from datetime import datetime, timezone
from typing import Dict, Any, List, Optional
from fastapi import HTTPException, status
import razorpay

from app.core.config import settings
from app.services.credit_service import CreditService
from app.services.supabase_service import get_supabase_client, _in_memory_db

# Ensure in-memory fallback store exists for payment_orders
if "payment_orders" not in _in_memory_db:
    _in_memory_db["payment_orders"] = {}

# Per-order lock to prevent race conditions between /verify and /webhook
_order_locks: Dict[str, asyncio.Lock] = {}

CREDIT_PACKAGES: Dict[int, Dict[str, Any]] = {
    10: {
        "minutes": 10,
        "price_inr": 99.0,
        "original_price_inr": 199.0,
        "name": "Trial Pack",
        "badge": "50% OFF • Try Live",
        "description": "10 minutes — low-risk starter to test live",
    },
    30: {
        "minutes": 30,
        "price_inr": 249.0,
        "original_price_inr": 499.0,
        "name": "Starter Pack",
        "badge": "50% OFF • Save 16%",
        "description": "30 minutes of live AI interview copilot",
    },
    60: {
        "minutes": 60,
        "price_inr": 449.0,
        "original_price_inr": 899.0,
        "name": "Pro Pack",
        "badge": "Most Popular",
        "description": "60 minutes — full 1-hour interview",
    },
    150: {
        "minutes": 150,
        "price_inr": 999.0,
        "original_price_inr": 1999.0,
        "name": "Season Pass",
        "badge": "Best Value • Save 33%",
        "description": "150 minutes for full interview season",
    },
}


def _get_order_lock(order_id: str) -> asyncio.Lock:
    if order_id not in _order_locks:
        _order_locks[order_id] = asyncio.Lock()
    return _order_locks[order_id]


def _is_real_razorpay_configured() -> bool:
    return bool(
        settings.RAZORPAY_KEY_ID
        and settings.RAZORPAY_KEY_SECRET
        and not settings.RAZORPAY_KEY_ID.startswith("rzp_test_mock")
        and not settings.RAZORPAY_KEY_SECRET.startswith("mock")
    )


class PaymentService:
    @staticmethod
    def get_packages() -> List[Dict[str, Any]]:
        """Returns available credit packages with tiered INR prices & New Year offer."""
        packages = []
        for minutes in sorted(CREDIT_PACKAGES.keys()):
            pkg = CREDIT_PACKAGES[minutes]
            price_inr = float(pkg["price_inr"])
            packages.append({
                "minutes": minutes,
                "name": pkg["name"],
                "price_inr": price_inr,
                "original_price_inr": float(pkg.get("original_price_inr", price_inr * 2)),
                "price_per_minute_inr": round(price_inr / minutes, 2),
                "badge": pkg["badge"],
                "description": pkg["description"],
            })
        return packages

    @staticmethod
    def _insert_order(order_record: Dict[str, Any]) -> None:
        client = get_supabase_client()
        if client:
            try:
                client.table("payment_orders").insert(order_record).execute()
                return
            except Exception as e:
                print(f"[PaymentService] Supabase payment_orders insert failed (using in-memory fallback): {e}")

        _in_memory_db["payment_orders"][order_record["gateway_order_id"]] = dict(order_record)

    @staticmethod
    def _get_order(gateway_order_id: str, user_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
        client = get_supabase_client()
        if client:
            try:
                query = client.table("payment_orders").select("*").eq("gateway_order_id", gateway_order_id)
                if user_id:
                    query = query.eq("user_id", user_id)
                res = query.execute()
                if res.data and len(res.data) > 0:
                    return res.data[0]
            except Exception as e:
                print(f"[PaymentService] Supabase payment_orders select failed (checking in-memory fallback): {e}")

        order = _in_memory_db["payment_orders"].get(gateway_order_id)
        if order and (user_id is None or order.get("user_id") == user_id):
            return order
        return None

    @staticmethod
    def _update_order(gateway_order_id: str, updates: Dict[str, Any]) -> None:
        client = get_supabase_client()
        if client:
            try:
                client.table("payment_orders").update(updates).eq("gateway_order_id", gateway_order_id).execute()
                return
            except Exception as e:
                print(f"[PaymentService] Supabase payment_orders update failed (updating in-memory fallback): {e}")

        if gateway_order_id in _in_memory_db["payment_orders"]:
            _in_memory_db["payment_orders"][gateway_order_id].update(updates)

    @staticmethod
    def get_user_orders(user_id: str, limit: int = 20) -> List[Dict[str, Any]]:
        """Returns recent payment orders for a user, newest first."""
        client = get_supabase_client()
        if client:
            try:
                res = (
                    client.table("payment_orders")
                    .select("*")
                    .eq("user_id", user_id)
                    .order("created_at", desc=True)
                    .limit(limit)
                    .execute()
                )
                if res.data is not None:
                    return [
                        {
                            "order_id": row["gateway_order_id"],
                            "payment_id": row.get("gateway_payment_id"),
                            "minutes_requested": row["minutes_requested"],
                            "amount_inr": float(row["amount_inr"]),
                            "status": row["status"],
                            "created_at": row.get("created_at"),
                        }
                        for row in res.data
                    ]
            except Exception as e:
                print(f"[PaymentService] Supabase get_user_orders failed (checking in-memory fallback): {e}")

        orders = [
            o for o in _in_memory_db["payment_orders"].values()
            if o.get("user_id") == user_id
        ]
        orders.sort(key=lambda x: x.get("created_at") or "", reverse=True)
        return [
            {
                "order_id": row["gateway_order_id"],
                "payment_id": row.get("gateway_payment_id"),
                "minutes_requested": row["minutes_requested"],
                "amount_inr": float(row["amount_inr"]),
                "status": row["status"],
                "created_at": row.get("created_at"),
            }
            for row in orders[:limit]
        ]

    @staticmethod
    def create_order(user_id: str, minutes: int, email: Optional[str] = None) -> Dict[str, Any]:
        """
        Creates a payment order for purchasing an allowed minutes package.
        Price is calculated strictly server-side at settings.PRICE_PER_MINUTE_INR.
        """
        if minutes not in CREDIT_PACKAGES:
            allowed = ", ".join(str(m) for m in sorted(CREDIT_PACKAGES.keys()))
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid package: {minutes} minutes. Allowed packages: {allowed} minutes."
            )

        pkg = CREDIT_PACKAGES[minutes]
        amount_inr = float(pkg["price_inr"])
        amount_paise = int(round(amount_inr * 100))
        is_mock = True
        gateway_order_id = f"order_mock_{uuid.uuid4().hex[:14]}"

        if _is_real_razorpay_configured():
            try:
                client = razorpay.Client(auth=(settings.RAZORPAY_KEY_ID, settings.RAZORPAY_KEY_SECRET))
                order_params = {
                    "amount": amount_paise,
                    "currency": "INR",
                    "receipt": f"rcpt_{user_id[:8]}_{uuid.uuid4().hex[:8]}",
                    "notes": {
                        "user_id": user_id,
                        "email": email or "",
                        "minutes": str(minutes),
                    },
                }
                razorpay_order = client.order.create(data=order_params)
                gateway_order_id = razorpay_order["id"]
                is_mock = False
            except Exception as e:
                print(f"[PaymentService] Razorpay order creation failed: {e}")
                if settings.ENVIRONMENT == "production":
                    raise HTTPException(
                        status_code=status.HTTP_502_BAD_GATEWAY,
                        detail=f"Razorpay order creation failed: {str(e)}"
                    )
                # In non-production, fall back to mock order so local testing still works
        elif settings.ENVIRONMENT == "production":
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Payment gateway is not configured on the server."
            )

        now_iso = datetime.now(timezone.utc).isoformat()
        order_record = {
            "user_id": user_id,
            "gateway_order_id": gateway_order_id,
            "minutes_requested": minutes,
            "amount_inr": amount_inr,
            "status": "CREATED",
            "created_at": now_iso,
            "updated_at": now_iso,
        }
        PaymentService._insert_order(order_record)

        return {
            "order_id": gateway_order_id,
            "gateway_order_id": gateway_order_id,
            "minutes_requested": minutes,
            "amount_inr": amount_inr,
            "amount_paise": amount_paise,
            "currency": "INR",
            "key_id": "" if is_mock else settings.RAZORPAY_KEY_ID,
            "is_mock": is_mock,
            "package_name": pkg["name"],
        }

    @staticmethod
    async def verify_payment(
        user_id: str,
        gateway_order_id: str,
        gateway_payment_id: str,
        gateway_signature: str,
        email: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Verifies payment HMAC-SHA256 signature server-side and atomically credits user's account.
        Protected by per-order lock for idempotency against duplicate/concurrent calls.
        """
        async with _get_order_lock(gateway_order_id):
            order = PaymentService._get_order(gateway_order_id, user_id=user_id)
            if not order:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Payment order not found for this user."
                )

            if order["status"] == "VERIFIED":
                current_balance = CreditService.get_user_balance(user_id, email=email)
                return {
                    "success": True,
                    "message": "Payment already verified",
                    "minutes_added": 0,
                    "remaining_seconds": current_balance["remaining_seconds"],
                    "remaining_minutes": current_balance["remaining_minutes"],
                    "order_id": gateway_order_id,
                    "payment_id": order.get("gateway_payment_id") or gateway_payment_id,
                }

            is_mock_order = gateway_order_id.startswith("order_mock_")
            is_signature_valid = False

            if _is_real_razorpay_configured() and not is_mock_order:
                try:
                    msg = f"{gateway_order_id}|{gateway_payment_id}".encode("utf-8")
                    expected_sig = hmac.new(
                        settings.RAZORPAY_KEY_SECRET.encode("utf-8"),
                        msg,
                        hashlib.sha256,
                    ).hexdigest()
                    is_signature_valid = hmac.compare_digest(expected_sig, gateway_signature)
                except Exception:
                    is_signature_valid = False
            elif settings.RAZORPAY_KEY_SECRET and not settings.RAZORPAY_KEY_SECRET.startswith("mock") and not is_mock_order:
                try:
                    msg = f"{gateway_order_id}|{gateway_payment_id}".encode("utf-8")
                    expected_sig = hmac.new(
                        settings.RAZORPAY_KEY_SECRET.encode("utf-8"),
                        msg,
                        hashlib.sha256,
                    ).hexdigest()
                    is_signature_valid = hmac.compare_digest(expected_sig, gateway_signature)
                except Exception:
                    is_signature_valid = False
            elif settings.ENVIRONMENT != "production" and is_mock_order:
                # Non-production mock checkout: allow explicit mock signature
                is_signature_valid = bool(gateway_signature and gateway_signature.startswith("sig_mock_"))

            if not is_signature_valid:
                PaymentService._update_order(
                    gateway_order_id,
                    {
                        "status": "FAILED",
                        "updated_at": datetime.now(timezone.utc).isoformat(),
                    },
                )
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Invalid payment cryptographic signature verification failed."
                )

            # Mark order VERIFIED before crediting (with lock held)
            PaymentService._update_order(
                gateway_order_id,
                {
                    "status": "VERIFIED",
                    "gateway_payment_id": gateway_payment_id,
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                },
            )

            minutes_to_add = int(order["minutes_requested"])
            new_balance_sec, new_balance_min = await CreditService.add_credits(
                user_id=user_id,
                amount_minutes=minutes_to_add,
                transaction_type="purchase",
                reference_id=gateway_payment_id,
                description=f"Purchased {minutes_to_add} minutes (Order {gateway_order_id})",
                email=email,
            )

            return {
                "success": True,
                "message": f"Payment verified! {minutes_to_add} minutes added to your account.",
                "minutes_added": minutes_to_add,
                "remaining_seconds": new_balance_sec,
                "remaining_minutes": new_balance_min,
                "order_id": gateway_order_id,
                "payment_id": gateway_payment_id,
            }

    @staticmethod
    def verify_webhook_signature(raw_body: bytes, signature_header: Optional[str]) -> bool:
        """Verifies Razorpay webhook X-Razorpay-Signature header using HMAC-SHA256."""
        secret = settings.RAZORPAY_WEBHOOK_SECRET or settings.RAZORPAY_KEY_SECRET
        if not secret or not signature_header:
            return False
        expected = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected, signature_header)

    @staticmethod
    async def handle_webhook(payload: Dict[str, Any]) -> Dict[str, Any]:
        """
        Handles Razorpay server-to-server webhook events as a reliable backup
        if the user closes the browser before /verify completes.
        """
        event = payload.get("event", "")
        payment_entity = (
            payload.get("payload", {})
            .get("payment", {})
            .get("entity", {})
        )
        order_id = payment_entity.get("order_id")
        payment_id = payment_entity.get("id")

        if not order_id:
            return {"status": "ignored", "reason": "no_order_id"}

        async with _get_order_lock(order_id):
            order = PaymentService._get_order(order_id, user_id=None)
            if not order:
                return {"status": "ignored", "reason": "order_not_found"}

            if event in ("payment.captured", "order.paid"):
                if order["status"] == "VERIFIED":
                    return {"status": "already_verified", "order_id": order_id}

                PaymentService._update_order(
                    order_id,
                    {
                        "status": "VERIFIED",
                        "gateway_payment_id": payment_id or "webhook_captured",
                        "updated_at": datetime.now(timezone.utc).isoformat(),
                    },
                )
                minutes_to_add = int(order["minutes_requested"])
                await CreditService.add_credits(
                    user_id=order["user_id"],
                    amount_minutes=minutes_to_add,
                    transaction_type="purchase",
                    reference_id=payment_id or order_id,
                    description=f"Webhook verified {minutes_to_add} minutes (Order {order_id})",
                )
                return {"status": "credited", "order_id": order_id, "minutes_added": minutes_to_add}

            if event == "payment.failed":
                if order["status"] != "VERIFIED":
                    PaymentService._update_order(
                        order_id,
                        {
                            "status": "FAILED",
                            "gateway_payment_id": payment_id,
                            "updated_at": datetime.now(timezone.utc).isoformat(),
                        },
                    )
                return {"status": "marked_failed", "order_id": order_id}

            return {"status": "ignored", "event": event}

import hashlib
import hmac
import json
from unittest.mock import patch, MagicMock
import pytest

from app.core.config import settings
from app.services.supabase_service import SupabaseService


def _sign_razorpay_payment(order_id: str, payment_id: str, secret: str) -> str:
    msg = f"{order_id}|{payment_id}".encode("utf-8")
    return hmac.new(secret.encode("utf-8"), msg, hashlib.sha256).hexdigest()


def _sign_webhook(raw_body: bytes, secret: str) -> str:
    return hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()


def test_public_packages_and_config_and_checkout_page(client):
    res_pkg = client.get("/api/payments/packages")
    assert res_pkg.status_code == 200
    pkgs = res_pkg.json()
    assert [p["minutes"] for p in pkgs] == [30, 60, 120, 300]
    assert pkgs[0]["price_inr"] == 300.0

    res_cfg = client.get("/api/payments/config")
    assert res_cfg.status_code == 200
    assert "razorpay_configured" in res_cfg.json()

    for route in ("/", "/credits", "/checkout", "/dashboard", "/terms", "/privacy", "/refund-policy", "/contact", "/download"):
        res_html = client.get(route)
        assert res_html.status_code == 200
        assert "ClueKit AI" in res_html.text
        assert "Testimonials" in res_html.text


def test_create_order_validation_and_auth(client, user_a_token):
    # Unauthenticated rejected
    assert client.post("/api/payments/create-order", json={"package_minutes": 60}).status_code == 401

    headers = {"Authorization": f"Bearer {user_a_token}"}
    # Invalid package rejected
    res_bad = client.post("/api/payments/create-order", json={"package_minutes": 45}, headers=headers)
    assert res_bad.status_code == 400

    # Valid package creates mock order in dev/test mode
    res_ok = client.post("/api/payments/create-order", json={"package_minutes": 60}, headers=headers)
    assert res_ok.status_code == 200
    data = res_ok.json()
    assert data["order_id"].startswith("order_mock_")
    assert data["minutes_requested"] == 60
    assert data["amount_inr"] == 600.0
    assert data["amount_paise"] == 60000
    assert data["is_mock"] is True


def test_full_purchase_and_deduct_e2e_mock_mode(client, user_a_token, user_a_id):
    headers = {"Authorization": f"Bearer {user_a_token}"}

    # 1. New user starts with 0 credits
    SupabaseService.ensure_profile(user_a_id, initial_credits=0)
    assert client.get("/api/credits", headers=headers).json()["remaining_minutes"] == 0.0

    # 2. Create order for 60 minutes
    order = client.post("/api/payments/create-order", json={"package_minutes": 60}, headers=headers).json()
    order_id = order["order_id"]

    # 3. Verify payment
    verify_res = client.post(
        "/api/payments/verify",
        json={
            "razorpay_order_id": order_id,
            "razorpay_payment_id": "pay_mock_12345",
            "razorpay_signature": "sig_mock_12345",
        },
        headers=headers,
    )
    assert verify_res.status_code == 200
    v_data = verify_res.json()
    assert v_data["success"] is True
    assert v_data["minutes_added"] == 60
    assert v_data["remaining_minutes"] == 60.0
    assert v_data["remaining_seconds"] == 3600

    # 4. Idempotent duplicate verify MUST NOT double-credit
    dup_res = client.post(
        "/api/payments/verify",
        json={
            "razorpay_order_id": order_id,
            "razorpay_payment_id": "pay_mock_12345",
            "razorpay_signature": "sig_mock_12345",
        },
        headers=headers,
    )
    assert dup_res.status_code == 200
    assert dup_res.json()["minutes_added"] == 0
    assert dup_res.json()["remaining_minutes"] == 60.0

    # 5. Deduct 120 seconds (2 minutes) during interview -> 58 minutes left
    deduct_res = client.post(
        "/api/credits/deduct",
        json={"seconds_used": 120, "session_id": "sess_e2e_1"},
        headers=headers,
    )
    assert deduct_res.status_code == 200
    assert deduct_res.json()["remaining_minutes"] == 58.0

    # 6. Payment history lists the verified order
    hist = client.get("/api/payments/history", headers=headers).json()
    assert len(hist["orders"]) == 1
    assert hist["orders"][0]["order_id"] == order_id
    assert hist["orders"][0]["status"] == "VERIFIED"


def test_real_razorpay_hmac_verification_and_tamper_rejection(client, user_a_token, user_b_token):
    settings.RAZORPAY_KEY_ID = "rzp_test_realkey123"
    settings.RAZORPAY_KEY_SECRET = "super_secret_rzp_key"

    mock_rzp_client = MagicMock()
    mock_rzp_client.order.create.return_value = {"id": "order_RZP_999"}

    headers_a = {"Authorization": f"Bearer {user_a_token}"}
    headers_b = {"Authorization": f"Bearer {user_b_token}"}

    with patch("app.services.payment_service.razorpay.Client", return_value=mock_rzp_client):
        order = client.post("/api/payments/create-order", json={"package_minutes": 120}, headers=headers_a).json()

    assert order["order_id"] == "order_RZP_999"
    assert order["is_mock"] is False
    assert order["key_id"] == "rzp_test_realkey123"

    # Cross-user verification rejected (User B cannot verify User A's order)
    valid_sig = _sign_razorpay_payment("order_RZP_999", "pay_RZP_777", "super_secret_rzp_key")
    cross_res = client.post(
        "/api/payments/verify",
        json={
            "razorpay_order_id": "order_RZP_999",
            "razorpay_payment_id": "pay_RZP_777",
            "razorpay_signature": valid_sig,
        },
        headers=headers_b,
    )
    assert cross_res.status_code == 404

    # Tampered signature rejected and marks order FAILED
    bad_res = client.post(
        "/api/payments/verify",
        json={
            "razorpay_order_id": "order_RZP_999",
            "razorpay_payment_id": "pay_RZP_777",
            "razorpay_signature": "tampered_signature",
        },
        headers=headers_a,
    )
    assert bad_res.status_code == 400

    # Valid signature succeeds and credits 120 minutes
    ok_res = client.post(
        "/api/payments/verify",
        json={
            "razorpay_order_id": "order_RZP_999",
            "razorpay_payment_id": "pay_RZP_777",
            "razorpay_signature": valid_sig,
        },
        headers=headers_a,
    )
    assert ok_res.status_code == 200
    assert ok_res.json()["remaining_minutes"] == 120.0


def test_razorpay_webhook_backup_fulfillment_and_idempotency(client, user_a_token):
    settings.RAZORPAY_KEY_ID = "rzp_test_realkey123"
    settings.RAZORPAY_KEY_SECRET = "super_secret_rzp_key"
    settings.RAZORPAY_WEBHOOK_SECRET = "webhook_secret_abc"

    mock_rzp_client = MagicMock()
    mock_rzp_client.order.create.return_value = {"id": "order_WH_001"}
    headers_a = {"Authorization": f"Bearer {user_a_token}"}

    with patch("app.services.payment_service.razorpay.Client", return_value=mock_rzp_client):
        client.post("/api/payments/create-order", json={"package_minutes": 30}, headers=headers_a)

    # Invalid webhook signature rejected
    body = json.dumps({
        "event": "payment.captured",
        "payload": {"payment": {"entity": {"id": "pay_WH_1", "order_id": "order_WH_001"}}},
    }).encode("utf-8")
    assert client.post("/api/payments/webhook", content=body, headers={"X-Razorpay-Signature": "bad"}).status_code == 400

    # Valid webhook credits user even if browser closed before /verify
    sig = _sign_webhook(body, "webhook_secret_abc")
    wh_res = client.post("/api/payments/webhook", content=body, headers={"X-Razorpay-Signature": sig})
    assert wh_res.status_code == 200
    assert wh_res.json()["status"] == "credited"
    assert client.get("/api/credits", headers=headers_a).json()["remaining_minutes"] == 30.0

    # Duplicate webhook is idempotent
    wh_dup = client.post("/api/payments/webhook", content=body, headers={"X-Razorpay-Signature": sig})
    assert wh_dup.status_code == 200
    assert wh_dup.json()["status"] == "already_verified"
    assert client.get("/api/credits", headers=headers_a).json()["remaining_minutes"] == 30.0

    # Subsequent client /verify call is also idempotent (still 30 minutes)
    client_sig = _sign_razorpay_payment("order_WH_001", "pay_WH_1", "super_secret_rzp_key")
    v_res = client.post(
        "/api/payments/verify",
        json={
            "razorpay_order_id": "order_WH_001",
            "razorpay_payment_id": "pay_WH_1",
            "razorpay_signature": client_sig,
        },
        headers=headers_a,
    )
    assert v_res.status_code == 200
    assert v_res.json()["minutes_added"] == 0
    assert v_res.json()["remaining_minutes"] == 30.0

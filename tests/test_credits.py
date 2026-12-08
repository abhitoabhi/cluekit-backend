import pytest
from app.services.credit_service import CreditService
from app.services.supabase_service import SupabaseService, _in_memory_db


@pytest.mark.asyncio
async def test_zero_balance_init(user_a_id):
    # New users receive 5 free trial minutes on first sign-up
    balance = CreditService.get_user_balance(user_a_id)
    assert balance["remaining_seconds"] == 300
    assert balance["remaining_minutes"] == 5.0


@pytest.mark.asyncio
async def test_positive_balance_and_topup(user_a_id):
    # Starts with 5 trial min + 60 purchased = 65 minutes
    new_sec, new_min = await CreditService.add_credits(
        user_id=user_a_id,
        amount_minutes=60,
        transaction_type="purchase",
        reference_id="order_123"
    )
    assert new_sec == 3900
    assert new_min == 65.0

    balance = CreditService.get_user_balance(user_a_id)
    assert balance["remaining_seconds"] == 3900
    assert balance["remaining_minutes"] == 65.0


@pytest.mark.asyncio
async def test_atomic_credit_deduction(user_a_id):
    # Starts with 5 trial min + 30 purchased = 35 minutes (= 2100 seconds)
    await CreditService.add_credits(user_a_id, amount_minutes=30, transaction_type="purchase")

    # Deduct 300 seconds (5 minutes) -> 1800 seconds = 30 minutes remaining
    rem_sec, rem_min = await CreditService.deduct_credits(user_a_id, 300, "session_1")
    assert rem_sec == 1800
    assert rem_min == 30.0

    # Deduct more than remaining -> should floor at 0
    rem_sec_final, _ = await CreditService.deduct_credits(user_a_id, 2500, "session_2")
    assert rem_sec_final == 0


def test_credits_rest_endpoint_unauthorized(client):
    res = client.get("/api/credits")
    assert res.status_code == 401


def test_credits_rest_endpoint_authorized(client, user_a_token, user_a_id):
    # Seed profile with 60 minutes (credits column stores minutes)
    SupabaseService.ensure_profile(user_a_id, initial_credits=60)

    headers = {"Authorization": f"Bearer {user_a_token}"}
    res = client.get("/api/credits", headers=headers)
    assert res.status_code == 200
    data = res.json()
    assert data["remaining_seconds"] == 3600
    assert data["remaining_minutes"] == 60.0


def test_user_a_cannot_access_user_b_data(client, user_a_token, user_b_token, user_a_id, user_b_id):
    # User A = 30 minutes, User B = 120 minutes
    SupabaseService.ensure_profile(user_a_id, initial_credits=30)
    SupabaseService.ensure_profile(user_b_id, initial_credits=120)

    # Request with User A's token
    res_a = client.get("/api/credits", headers={"Authorization": f"Bearer {user_a_token}"})
    assert res_a.status_code == 200
    assert res_a.json()["remaining_seconds"] == 1800  # 30 min * 60

    # Request with User B's token
    res_b = client.get("/api/credits", headers={"Authorization": f"Bearer {user_b_token}"})
    assert res_b.status_code == 200
    assert res_b.json()["remaining_seconds"] == 7200  # 120 min * 60


def test_topup_rest_endpoint(client, user_a_token, user_a_id):
    headers = {"Authorization": f"Bearer {user_a_token}"}
    # Top up 60 min package
    res = client.post(
        "/api/credits/topup",
        json={"package_minutes": 60, "reference_id": "pay_test_001"},
        headers=headers
    )
    assert res.status_code == 200
    data = res.json()
    assert data["remaining_seconds"] == 3900
    assert data["remaining_minutes"] == 65.0

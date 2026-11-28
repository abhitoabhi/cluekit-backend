import time
import pytest
import jwt
from fastapi.testclient import TestClient
from app.main import app
from app.core.config import settings
from app.services.supabase_service import _in_memory_db

TEST_JWT_SECRET = "test-secret-key-for-unit-testing-32bytes!"


@pytest.fixture(autouse=True)
def setup_test_env():
    # Setup test environment
    settings.ENVIRONMENT = "test"
    settings.SUPABASE_JWT_SECRET = TEST_JWT_SECRET
    settings.SUPABASE_URL = ""
    settings.SUPABASE_SECRET_KEY = ""
    settings.SUPABASE_SERVICE_ROLE_KEY = ""
    settings.DEEPGRAM_API_KEY = ""
    settings.LLM_API_KEY = ""
    settings.GEMINI_API_KEY = ""
    settings.RAZORPAY_KEY_ID = ""
    settings.RAZORPAY_KEY_SECRET = ""
    settings.RAZORPAY_WEBHOOK_SECRET = ""
    # Reset in-memory DB
    _in_memory_db["profiles"].clear()
    _in_memory_db["credit_transactions"].clear()
    if "payment_orders" in _in_memory_db:
        _in_memory_db["payment_orders"].clear()
    yield


@pytest.fixture
def client():
    return TestClient(app)


def create_test_token(user_id: str, email: str = "test@cluekit.ai", expired: bool = False) -> str:
    now = int(time.time())
    exp = now - 3600 if expired else now + 3600
    payload = {
        "sub": user_id,
        "email": email,
        "aud": "authenticated",
        "role": "authenticated",
        "iat": now,
        "exp": exp
    }
    return jwt.encode(payload, TEST_JWT_SECRET, algorithm="HS256")


@pytest.fixture
def user_a_id():
    return "11111111-1111-1111-1111-111111111111"


@pytest.fixture
def user_b_id():
    return "22222222-2222-2222-2222-222222222222"


@pytest.fixture
def user_a_token(user_a_id):
    return create_test_token(user_a_id, "user_a@cluekit.ai")


@pytest.fixture
def user_b_token(user_b_id):
    return create_test_token(user_b_id, "user_b@cluekit.ai")


@pytest.fixture
def expired_token(user_a_id):
    return create_test_token(user_a_id, "user_a@cluekit.ai", expired=True)

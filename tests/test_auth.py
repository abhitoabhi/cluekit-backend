import pytest
from app.core.auth import decode_supabase_jwt, AuthError


def test_valid_jwt(user_a_token, user_a_id):
    payload = decode_supabase_jwt(user_a_token)
    assert payload["sub"] == user_a_id
    assert payload["email"] == "user_a@cluekit.ai"


def test_invalid_jwt():
    with pytest.raises(AuthError) as exc_info:
        decode_supabase_jwt("invalid.token.structure")
    assert exc_info.value.code == "INVALID_TOKEN"


def test_expired_jwt(expired_token):
    with pytest.raises(AuthError) as exc_info:
        decode_supabase_jwt(expired_token)
    assert exc_info.value.code == "EXPIRED_TOKEN"


def test_health_endpoint(client):
    response = client.get("/api/health")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "ok"
    assert data["service"] == "cluekit-backend"
    assert "timestamp" in data

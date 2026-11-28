from unittest.mock import patch
from app.services.supabase_service import SupabaseService


def test_prepare_context_endpoint_caps_and_summarizes(client, user_a_token):
    assert client.post("/api/interview/prepare-context", json={}).status_code == 401

    headers = {"Authorization": f"Bearer {user_a_token}"}
    res = client.post(
        "/api/interview/prepare-context",
        json={
            "company": "Stripe",
            "role_description": "Senior Backend Engineer working on payments.",
            "resume_text": "6 years Python, FastAPI, Postgres. Built distributed ledger." * 80,
        },
        headers=headers,
    )
    assert res.status_code == 200
    data = res.json()
    assert "Stripe" in data["summary"]
    assert data["char_count"] <= 2000


def test_ws_start_interview_stores_and_uses_interview_context(client, user_a_token, user_a_id):
    SupabaseService.ensure_profile(user_a_id, initial_credits=10)
    captured = {}

    async def fake_stream(question, context=None, image_base64=None, interview_context=None):
        captured["interview_context"] = interview_context
        yield "Tailored answer"

    with patch("app.websocket.interview_manager.LLMService.generate_answer_stream", side_effect=fake_stream):
        with client.websocket_connect(f"/ws/interview?token={user_a_token}") as ws:
            ws.send_json({
                "type": "start_interview",
                "company": "Google",
                "role_description": "Distributed Systems SWE",
                "resume_summary": "Target Company: Google\nCore Stack: Go, Python, Spanner",
            })
            started = ws.receive_json()
            assert started["type"] == "interview_started"

            ws.send_json({"type": "answer_request", "question": "Tell me about a system you built."})
            msgs = []
            while True:
                m = ws.receive_json()
                msgs.append(m)
                if m["type"] == "answer_complete":
                    break

            assert "Google" in (captured.get("interview_context") or "")
            assert "Spanner" in (captured.get("interview_context") or "")

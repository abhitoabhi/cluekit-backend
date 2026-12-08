import pytest
from fastapi.testclient import TestClient
from app.services.supabase_service import SupabaseService


def test_electron_backend_end_to_end_flow(client: TestClient, user_a_token, user_a_id):
    """
    Simulates the exact communication sequence performed by cluekitelectron:
    1. REST: Auth & Fetch Credits
    2. REST: Top-up credits
    3. WS: Connect with token
    4. WS: start_interview
    5. WS: Stream binary audio frames
    6. WS: Receive STT transcript
    7. WS: trigger-answer -> stream LLM response
    8. WS: ping/pong & live timer sync
    9. WS: stop_interview -> server elapsed calculation & atomic credit deduction
    """
    # 1. Fetch initial credits via REST
    headers = {"Authorization": f"Bearer {user_a_token}"}
    res = client.get("/api/credits", headers=headers)
    assert res.status_code == 200
    assert res.json()["remaining_seconds"] == 300

    # 2. Top-up 60 minutes (= 3600 seconds)
    topup_res = client.post(
        "/api/credits/topup",
        json={"package_minutes": 60, "reference_id": "e2e_test_order"},
        headers=headers
    )
    assert topup_res.status_code == 200
    assert topup_res.json()["remaining_seconds"] == 3900

    # 3. WebSocket connect (cluekitelectron main.js bridge)
    with client.websocket_connect(f"/ws/interview?token={user_a_token}") as ws:
        # 4. Start interview
        ws.send_json({"type": "start_interview"})
        start_msg = ws.receive_json()
        assert start_msg["type"] == "interview_started"
        assert start_msg["remaining_seconds"] == 3900

        # 5. Send raw PCM audio chunks (microphone stream)
        ws.send_bytes(b"\x00" * 640)

        # 6. Trigger Answer
        ws.send_json({
            "type": "answer_request",
            "question": "Explain async/await in JavaScript."
        })

        # Expect answer_start
        assert ws.receive_json()["type"] == "answer_start"

        # Collect streamed chunks
        chunks = []
        while True:
            msg = ws.receive_json()
            if msg["type"] == "answer_chunk":
                chunks.append(msg["text"])
            elif msg["type"] == "answer_complete":
                break

        assert len(chunks) > 0

        # 7. Ping / Heartbeat
        ws.send_json({"type": "ping"})
        assert ws.receive_json()["type"] == "pong"
        assert ws.receive_json()["type"] == "timer_update"

        # 8. Stop Interview
        ws.send_json({"type": "stop_interview"})
        ended_msg = ws.receive_json()
        assert ended_msg["type"] == "interview_ended"
        assert "elapsed_seconds" in ended_msg
        assert "remaining_seconds" in ended_msg

import pytest
from unittest.mock import patch, AsyncMock
from fastapi.testclient import TestClient
from app.services.supabase_service import SupabaseService
from app.services.credit_service import CreditService
from app.websocket.interview_manager import interview_manager


def test_ws_missing_token(client: TestClient):
    with client.websocket_connect("/ws/interview") as ws:
        msg = ws.receive_json()
        assert msg["type"] == "error"
        assert msg["code"] == "UNAUTHORIZED"


def test_ws_invalid_token(client: TestClient):
    with client.websocket_connect("/ws/interview?token=invalid.jwt.token") as ws:
        msg = ws.receive_json()
        assert msg["type"] == "error"
        assert msg["code"] == "INVALID_TOKEN"


def test_ws_expired_token(client: TestClient, expired_token):
    with client.websocket_connect(f"/ws/interview?token={expired_token}") as ws:
        msg = ws.receive_json()
        assert msg["type"] == "error"
        assert msg["code"] == "EXPIRED_TOKEN"


def test_ws_zero_balance_rejection(client: TestClient, user_a_token, user_a_id):
    # User A has 0 credits
    SupabaseService.ensure_profile(user_a_id, initial_credits=0)

    with client.websocket_connect(f"/ws/interview?token={user_a_token}") as ws:
        msg = ws.receive_json()
        assert msg["type"] == "error"
        assert msg["code"] == "NO_CREDITS"


def test_ws_interview_flow_and_answer_streaming(client: TestClient, user_a_token, user_a_id):
    # Give User A 60 minutes (= 3600 seconds internally)
    SupabaseService.ensure_profile(user_a_id, initial_credits=60)

    with client.websocket_connect(f"/ws/interview?token={user_a_token}") as ws:
        # 1. Start interview
        ws.send_json({"type": "start_interview"})
        start_msg = ws.receive_json()
        assert start_msg["type"] == "interview_started"
        assert start_msg["remaining_seconds"] == 3600
        assert "session_id" in start_msg

        # 2. Test ping / pong
        ws.send_json({"type": "ping"})
        pong_msg = ws.receive_json()
        assert pong_msg["type"] == "pong"
        # Optional timer update
        timer_msg = ws.receive_json()
        assert timer_msg["type"] == "timer_update"

        # 3. Simulate transcript delivery (e.g. from Deepgram)
        session = interview_manager.get_session(user_a_id)
        assert session is not None

        # Verify on_deepgram_transcript sends transcript to client and DOES NOT call LLM
        with patch("app.services.llm_service.LLMService.generate_answer_stream") as mock_llm:
            # Trigger transcript callback
            import asyncio
            asyncio.run(session.on_deepgram_transcript("Can you explain React hooks?", is_final=True))
            
            transcript_msg = ws.receive_json()
            assert transcript_msg["type"] == "transcript"
            assert transcript_msg["text"] == "Can you explain React hooks?"
            assert transcript_msg["is_final"] is True

            # Assert LLM was NOT called for transcript chunk!
            mock_llm.assert_not_called()

        # 4. User clicks Answer -> answer_request (Answer button calls LLM)
        ws.send_json({
            "type": "answer_request",
            "question": "Can you explain useMemo and useCallback?"
        })

        # Expect answer_start
        ans_start = ws.receive_json()
        assert ans_start["type"] == "answer_start"

        # Receive streamed answer chunks
        chunks = []
        while True:
            msg = ws.receive_json()
            if msg["type"] == "answer_chunk":
                chunks.append(msg["text"])
            elif msg["type"] == "answer_complete":
                break

        assert len(chunks) > 0
        full_text = "".join(chunks)
        assert len(full_text) > 0

        # 5. Stop interview
        ws.send_json({"type": "stop_interview"})
        stop_msg = ws.receive_json()
        assert stop_msg["type"] == "interview_ended"
        assert "elapsed_seconds" in stop_msg
        assert "remaining_seconds" in stop_msg


def test_ws_duplicate_active_session_rejected(client: TestClient, user_a_token, user_a_id):
    # Give User A 30 minutes
    SupabaseService.ensure_profile(user_a_id, initial_credits=30)

    with client.websocket_connect(f"/ws/interview?token={user_a_token}") as ws1:
        ws1.send_json({"type": "start_interview"})
        ws1.receive_json()  # interview_started

        # Try to open second session with same user token
        with client.websocket_connect(f"/ws/interview?token={user_a_token}") as ws2:
            msg = ws2.receive_json()
            assert msg["type"] == "error"
            assert msg["code"] == "DUPLICATE_SESSION"

        # Cleanly stop ws1
        ws1.send_json({"type": "stop_interview"})
        ws1.receive_json()  # interview_ended


def test_ws_multiple_users_concurrent_sessions(client: TestClient, user_a_token, user_b_token, user_a_id, user_b_id):
    # User A = 30 min (1800 sec), User B = 60 min (3600 sec)
    SupabaseService.ensure_profile(user_a_id, initial_credits=30)
    SupabaseService.ensure_profile(user_b_id, initial_credits=60)

    with client.websocket_connect(f"/ws/interview?token={user_a_token}") as ws_a:
        with client.websocket_connect(f"/ws/interview?token={user_b_token}") as ws_b:
            # User A starts interview
            ws_a.send_json({"type": "start_interview"})
            msg_a = ws_a.receive_json()
            assert msg_a["type"] == "interview_started"
            assert msg_a["remaining_seconds"] == 1800

            # User B starts interview concurrently
            ws_b.send_json({"type": "start_interview"})
            msg_b = ws_b.receive_json()
            assert msg_b["type"] == "interview_started"
            assert msg_b["remaining_seconds"] == 3600

            # User A stops
            ws_a.send_json({"type": "stop_interview"})
            end_a = ws_a.receive_json()
            assert end_a["type"] == "interview_ended"

            # User B stops
            ws_b.send_json({"type": "stop_interview"})
            end_b = ws_b.receive_json()
            assert end_b["type"] == "interview_ended"

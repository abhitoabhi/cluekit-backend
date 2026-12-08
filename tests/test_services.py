import pytest
from app.services.credit_service import CreditService
from app.services.supabase_service import SupabaseService
from app.services.llm_service import LLMService
from app.services.deepgram_service import DeepgramStreamService


@pytest.mark.asyncio
async def test_credit_service_full_flow():
    user_id = "test-service-user-001"
    
    # 1. Initial balance is 5 free trial minutes (300 seconds)
    balance = CreditService.get_user_balance(user_id)
    assert balance["remaining_seconds"] == 300
    assert balance["remaining_minutes"] == 5.0

    # 2. Add 30 minutes (stored as 30 in DB credits column → 1800 seconds internally)
    sec, mins = await CreditService.add_credits(
        user_id=user_id,
        amount_minutes=30,
        transaction_type="purchase",
        reference_id="tx_order_001"
    )
    assert sec == 2100
    assert mins == 35.0

    # 3. Deduct 600 seconds (10 minutes)
    rem_sec, rem_mins = await CreditService.deduct_credits(
        user_id=user_id,
        seconds_to_deduct=600,
        reference_id="sess_001"
    )
    assert rem_sec == 1500
    assert rem_mins == 25.0

    # 4. Over-deduction: attempt to deduct 5000 seconds, balance must cap at 0 (never negative)
    final_sec, final_mins = await CreditService.deduct_credits(
        user_id=user_id,
        seconds_to_deduct=5000,
        reference_id="sess_002"
    )
    assert final_sec == 0
    assert final_mins == 0.0


@pytest.mark.asyncio
async def test_llm_service_streaming():
    chunks = []
    async for chunk in LLMService.generate_answer_stream(question="Explain quicksort vs mergesort"):
        chunks.append(chunk)

    assert len(chunks) > 0
    full_output = "".join(chunks)
    assert len(full_output) > 0


@pytest.mark.asyncio
async def test_deepgram_service_start_stop():
    transcripts_received = []

    async def callback(text: str, is_final: bool):
        transcripts_received.append((text, is_final))

    service = DeepgramStreamService(on_transcript_callback=callback)
    started = await service.start()
    assert started is True

    # Send dummy bytes
    await service.send_audio(b"\x00" * 320)

    # Stop service
    await service.stop()
    assert service._is_running is False

from typing import Optional, Literal
from pydantic import BaseModel, Field


# --- REST Schemas ---

class HealthResponse(BaseModel):
    status: str = "ok"
    service: str = "cluekit-backend"
    timestamp: str


class CreditsResponse(BaseModel):
    remaining_seconds: int = Field(..., description="Remaining interview time in seconds")
    remaining_minutes: float = Field(..., description="Remaining interview time in minutes")


class CreditTransactionResponse(BaseModel):
    id: str
    user_id: str
    amount_seconds: int
    transaction_type: str
    reference_id: Optional[str] = None
    description: Optional[str] = None
    created_at: str


class TopupCreditsRequest(BaseModel):
    package_minutes: int = Field(..., description="Minutes purchased, e.g. 30, 60, 120, 300")
    reference_id: str = Field(..., description="Payment ID or Order reference ID")
    description: Optional[str] = "Credits Top-up"


class DeductCreditsRequest(BaseModel):
    seconds_used: int = Field(..., ge=0, description="Seconds consumed during interview session")
    session_id: Optional[str] = Field(None, description="Session reference ID for audit log")


# --- Payment Schemas ---

class PaymentPackage(BaseModel):
    minutes: int
    name: str
    price_inr: float
    price_per_minute_inr: float
    badge: Optional[str] = None
    description: str


class CreateOrderRequest(BaseModel):
    package_minutes: int = Field(..., description="Minutes package to purchase (30, 60, 120, or 300)")


class CreateOrderResponse(BaseModel):
    order_id: str
    minutes_requested: int
    amount_inr: float
    amount_paise: int
    currency: str = "INR"
    key_id: str = ""
    is_mock: bool = False
    package_name: str = ""


class VerifyPaymentRequest(BaseModel):
    razorpay_order_id: str = Field(..., min_length=1)
    razorpay_payment_id: str = Field(..., min_length=1)
    razorpay_signature: str = Field(..., min_length=1)


class VerifyPaymentResponse(BaseModel):
    success: bool
    message: str
    minutes_added: int
    remaining_seconds: int
    remaining_minutes: float
    order_id: str
    payment_id: str


class PaymentOrderItem(BaseModel):
    order_id: str
    payment_id: Optional[str] = None
    minutes_requested: int
    amount_inr: float
    status: str
    created_at: Optional[str] = None


class PaymentHistoryResponse(BaseModel):
    orders: list[PaymentOrderItem]



# --- WebSocket Messages (Client -> Server) ---

class WSClientStartInterview(BaseModel):
    type: Literal["start_interview"] = "start_interview"


class WSClientAudio(BaseModel):
    type: Literal["audio"] = "audio"
    data: Optional[str] = None  # Base64 encoded audio chunk if sent via JSON


class WSClientAnswerRequest(BaseModel):
    type: Literal["answer_request"] = "answer_request"
    question: str = Field(..., min_length=1, description="Interview question to answer")
    context: Optional[str] = None


class WSClientStopInterview(BaseModel):
    type: Literal["stop_interview"] = "stop_interview"


class WSClientPing(BaseModel):
    type: Literal["ping"] = "ping"


# --- WebSocket Messages (Server -> Client) ---

class WSServerInterviewStarted(BaseModel):
    type: Literal["interview_started"] = "interview_started"
    session_id: str
    started_at: str
    remaining_seconds: int


class WSServerTranscript(BaseModel):
    type: Literal["transcript"] = "transcript"
    text: str
    is_final: bool = False


class WSServerAnswerStart(BaseModel):
    type: Literal["answer_start"] = "answer_start"


class WSServerAnswerChunk(BaseModel):
    type: Literal["answer_chunk"] = "answer_chunk"
    text: str


class WSServerAnswerComplete(BaseModel):
    type: Literal["answer_complete"] = "answer_complete"


class WSServerTimerUpdate(BaseModel):
    type: Literal["timer_update"] = "timer_update"
    elapsed_seconds: int
    remaining_seconds: int


class WSServerInterviewEnded(BaseModel):
    type: Literal["interview_ended"] = "interview_ended"
    session_id: str
    elapsed_seconds: int
    remaining_seconds: int
    remaining_minutes: float


class WSServerError(BaseModel):
    type: Literal["error"] = "error"
    code: str
    message: str


class WSServerPong(BaseModel):
    type: Literal["pong"] = "pong"

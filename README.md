# ClueKit Backend (FastAPI)

Production-grade, asynchronous backend for **ClueKit AI Technical Interview Copilot**.

Built with **FastAPI**, **Supabase Auth & PostgreSQL**, **Deepgram Live Streaming STT**, **Google Gemini LLM Streaming**, and **WebSockets**.

---

## Architecture Overview

```
 Google Login -> Supabase Auth -> Supabase JWT
       |
       v
 Electron Desktop App
       |  (WebSocket wss://.../ws/interview?token=JWT)
       v
 FastAPI Backend
 ├── Supabase JWT Verification (Extract user_id from sub)
 ├── Credit Verification (credits = remaining interview seconds)
 ├── One Active Session Enforcement
 ├── Deepgram Live Streaming STT (Audio chunks -> Real-time Transcripts)
 │     └── Real-time Transcript Events -> Electron (LLM is NOT called)
 ├── Live Answer Generation (Triggered ONLY when user clicks Answer)
 │     └── Async Gemini Streaming -> Electron (`answer_chunk`)
 └── Stop Interview / Disconnect
       ├── Server-side Elapsed Time Calculation
       ├── Atomic Credit Deduction
       └── Usage Transaction Audit Log
```

---

## 1. Installation & Quickstart

### Prerequisites
- Python 3.11+ (Python 3.13 supported)
- Virtual environment (`venv`)

### Setup
```bash
# Navigate to backend directory
cd backend

# Create and activate virtual environment
python -m venv .venv
# On Windows:
.venv\Scripts\activate
# On macOS/Linux:
source .venv/bin/activate

# Install dependencies
pip install -r requirements.txt
```

### Running the Server
```bash
uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
```

---

## 2. Environment Variables

Create a `.env` file in `backend/` (see `.env.example`):

```env
# Server Configuration
ENVIRONMENT=development
PROJECT_NAME="ClueKit AI Backend"

# Supabase Credentials
SUPABASE_URL=https://your-project.supabase.co
SUPABASE_SECRET_KEY=your-supabase-service-role-secret-key
SUPABASE_JWT_SECRET=your-supabase-jwt-secret

# Speech-to-Text API
DEEPGRAM_API_KEY=your-deepgram-api-key

# LLM API Configuration
LLM_API_KEY=your-gemini-or-openai-api-key
LLM_MODEL=gemini-2.5-flash

# Security & CORS
CORS_ORIGINS=http://localhost:3000,http://localhost:5173,http://localhost:8000,app://.,cluekit://*
```

---

## 3. Supabase Database Setup

Run `schema.sql` in your **Supabase SQL Editor**.

### Database Schema

#### `public.profiles`
- `id` (`uuid`, primary key, references `auth.users(id)`)
- `email` (`text`, not null)
- `name` (`text`)
- `credits` (`integer`, default `0`, represents **REMAINING INTERVIEW SECONDS**)
- `created_at` (`timestamptz`)
- `updated_at` (`timestamptz`)

#### `public.credit_transactions`
- `id` (`uuid`, primary key)
- `user_id` (`uuid`, references `profiles(id)`)
- `amount_seconds` (`integer`, positive for purchase/bonus/refund, negative for usage)
- `transaction_type` (`purchase`, `usage`, `refund`, `bonus`, `admin_adjustment`)
- `reference_id` (`text`, session ID or payment ID)
- `description` (`text`)
- `created_at` (`timestamptz`)

### Atomic Deduction RPC
`public.deduct_user_credits(p_user_id, p_used_seconds, p_reference_id, p_description)`
Uses `SELECT ... FOR UPDATE` row-level locking to atomically deduct elapsed seconds, cap deduction at available balance (preventing negative credits), and insert a `usage` audit transaction.

---

## 4. REST API Endpoints

### `GET /api/health`
Public health check endpoint.
```json
{
  "status": "ok",
  "service": "cluekit-backend",
  "timestamp": "2026-09-05T01:24:00+00:00"
}
```

### `GET /api/credits`
Returns remaining interview time for the authenticated user.
- **Headers**: `Authorization: Bearer <Supabase_Access_Token>`
- **Security**: Extracts `user_id` strictly from JWT `sub`. Frontend `user_id` is never accepted.
```json
{
  "remaining_seconds": 3600,
  "remaining_minutes": 60.0
}
```

### `POST /api/credits/topup`
Top-up endpoint for verified payments.
- **Headers**: `Authorization: Bearer <Supabase_Access_Token>`
- **Body**:
```json
{
  "package_minutes": 60,
  "reference_id": "order_razorpay_123"
}
```

---

## 5. WebSocket Live Interview Protocol

### Endpoint
`ws://localhost:8000/ws/interview?token=<SUPABASE_JWT_ACCESS_TOKEN>`

### Authentication & Lifecycle
1. Connect with Supabase JWT access token.
2. Backend verifies JWT and checks `credits > 0`.
3. Ensures **only one active session per user**.

### Client -> Server Events

| Event | Payload | Description |
|---|---|---|
| `start_interview` | `{"type": "start_interview"}` | Initializes session, starts Deepgram STT stream |
| `audio` | Binary frame or `{"type": "audio", "data": "<base64>"}` | Forwards microphone audio chunks to Deepgram |
| `answer_request` | `{"type": "answer_request", "question": "..."}` | Calls LLM **only once** and streams response |
| `stop_interview` | `{"type": "stop_interview"}` | Stops STT, calculates server elapsed time, atomically deducts credits |
| `ping` | `{"type": "ping"}` | Keep-alive heartbeat, returns `pong` and `timer_update` |

### Server -> Client Events

| Event | Payload | Description |
|---|---|---|
| `interview_started` | `{"type": "interview_started", "session_id": "...", "started_at": "...", "remaining_seconds": 3600}` | Session confirmation |
| `transcript` | `{"type": "transcript", "text": "...", "is_final": true}` | Real-time speech transcription |
| `answer_start` | `{"type": "answer_start"}` | Signals LLM answer stream starting |
| `answer_chunk` | `{"type": "answer_chunk", "text": "..."}` | Streamed LLM token/text chunk |
| `answer_complete` | `{"type": "answer_complete"}` | Signals LLM answer stream complete |
| `timer_update` | `{"type": "timer_update", "elapsed_seconds": 30, "remaining_seconds": 3570}` | Live server time synchronization |
| `interview_ended` | `{"type": "interview_ended", "session_id": "...", "elapsed_seconds": 120, "remaining_seconds": 3480, "remaining_minutes": 58.0}` | Session finalized with updated balance |
| `error` | `{"type": "error", "code": "...", "message": "..."}` | Structured error notification |
| `pong` | `{"type": "pong"}` | Heartbeat response |

---

## 6. Critical Rules & Guardrails

1. **LLM Trigger Rule**: The LLM is **ONLY** invoked when the user explicitly triggers `answer_request` (Answer button). Transcripts from Deepgram NEVER trigger the LLM.
2. **Time-Based Billing**: Users are charged strictly for **elapsed interview seconds** using server timestamps as the single source of truth.
3. **Atomic Deduction**: Credits are deducted at session stop/disconnect via atomic database operations. Credits can never drop below zero.
4. **Session Isolation**: Each user session is strictly isolated in memory and database.

---

## 7. Running Tests

The test suite covers JWT authentication, credit balance operations, atomic deduction, WebSocket lifecycle, STT, LLM streaming, duplicate session prevention, and concurrency.

```bash
# Run all tests with verbose output
pytest tests -v
```

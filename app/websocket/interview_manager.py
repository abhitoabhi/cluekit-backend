import asyncio
import json
import uuid
from datetime import datetime, timezone
from typing import Dict, Optional, Any
from fastapi import WebSocket, WebSocketDisconnect
from app.services.credit_service import CreditService
from app.services.deepgram_service import DeepgramStreamService
from app.services.llm_service import LLMService


class InterviewSession:
    def __init__(self, session_id: str, user_id: str, websocket: WebSocket, access_token: Optional[str] = None, email: Optional[str] = None):
        self.session_id: str = session_id
        self.user_id: str = user_id
        self.email: Optional[str] = email
        self.access_token: Optional[str] = access_token
        self.websocket: WebSocket = websocket
        self.started_at: datetime = datetime.now(timezone.utc)
        self.last_activity_at: datetime = datetime.now(timezone.utc)
        self.is_active: bool = False
        self.answer_generation_in_progress: bool = False
        self.deepgram_service: Optional[DeepgramStreamService] = None
        self.is_finalized: bool = False
        self.lock: asyncio.Lock = asyncio.Lock()
        self.transcript_history: list[str] = []
        self.interview_context: Optional[str] = None

    async def send_json(self, data: Dict[str, Any]):
        try:
            await self.websocket.send_json(data)
        except Exception as e:
            print(f"[InterviewSession {self.session_id}] send_json error: {e}")

    async def on_deepgram_transcript(self, text: str, is_final: bool):
        """
        Callback from Deepgram streaming STT.
        Sends transcript to Electron client.
        DOES NOT call LLM.
        """
        # If an answer is currently being generated, ignore trailing audio from the answered question
        if self.answer_generation_in_progress:
            return

        if is_final:
            # Deduplicate: skip if the exact same text just arrived
            if not self.transcript_history or self.transcript_history[-1] != text:
                self.transcript_history.append(text)
            if len(self.transcript_history) > 30:
                self.transcript_history.pop(0)

        await self.send_json({
            "type": "transcript",
            "text": text,
            "is_final": is_final
        })


class InterviewManager:
    def __init__(self):
        # Map user_id -> active InterviewSession
        self._active_sessions: Dict[str, InterviewSession] = {}
        self._manager_lock: asyncio.Lock = asyncio.Lock()

    def get_session(self, user_id: str) -> Optional[InterviewSession]:
        return self._active_sessions.get(user_id)

    async def handle_websocket(self, websocket: WebSocket, user_id: str, access_token: Optional[str] = None, email: Optional[str] = None, user_metadata: Optional[Dict[str, Any]] = None):
        """
        Main handler for an authenticated WebSocket interview connection.
        """
        await websocket.accept()

        # Check user's credit balance (must be > 0 seconds)
        balance = CreditService.get_user_balance(user_id, access_token=access_token, email=email, user_metadata=user_metadata)
        if balance["remaining_seconds"] <= 0:
            await websocket.send_json({
                "type": "error",
                "code": "NO_CREDITS",
                "message": "You have 0 interview credits remaining. Please purchase credits to start an interview."
            })
            await websocket.close(code=4003)
            return

        # Check for existing active session for this user (only ONE active session per user)
        async with self._manager_lock:
            existing = self._active_sessions.get(user_id)
            if existing and existing.is_active and not existing.is_finalized:
                await websocket.send_json({
                    "type": "error",
                    "code": "DUPLICATE_SESSION",
                    "message": "An active interview session already exists for this account."
                })
                await websocket.close(code=4009)
                return

            session_id = str(uuid.uuid4())
            session = InterviewSession(session_id, user_id, websocket, access_token=access_token, email=email)
            self._active_sessions[user_id] = session

        try:
            await self._event_loop(session)
        except WebSocketDisconnect:
            print(f"[WebSocket] User {user_id} disconnected.")
        except Exception as e:
            print(f"[WebSocket] User {user_id} error: {e}")
            await session.send_json({
                "type": "error",
                "code": "INTERNAL_ERROR",
                "message": f"Server error: {str(e)}"
            })
        finally:
            # Clean up and finalize session on disconnect
            await self.finalize_session(session)
            async with self._manager_lock:
                if self._active_sessions.get(user_id) == session:
                    del self._active_sessions[user_id]

    async def _event_loop(self, session: InterviewSession):
        while True:
            # Handle both text (JSON) and binary (audio) messages
            msg = await session.websocket.receive()
            session.last_activity_at = datetime.now(timezone.utc)

            if "bytes" in msg and msg["bytes"]:
                # Raw audio chunk from Electron
                if session.is_active and session.deepgram_service:
                    await session.deepgram_service.send_audio(msg["bytes"])
                continue

            if "text" in msg and msg["text"]:
                try:
                    payload = json.loads(msg["text"])
                except Exception:
                    await session.send_json({
                        "type": "error",
                        "code": "INVALID_JSON",
                        "message": "Invalid JSON format in message payload."
                    })
                    continue

                msg_type = payload.get("type")

                if msg_type == "start_interview":
                    await self._handle_start(
                        session,
                        company=payload.get("company", ""),
                        role_description=payload.get("role_description", ""),
                        resume_summary=payload.get("resume_summary", ""),
                    )

                elif msg_type == "audio":
                    # Audio chunk via JSON base64
                    b64_data = payload.get("data")
                    if b64_data and session.is_active and session.deepgram_service:
                        import base64
                        try:
                            audio_bytes = base64.b64decode(b64_data)
                            await session.deepgram_service.send_audio(audio_bytes)
                        except Exception as e:
                            print(f"[WebSocket] Error decoding audio base64: {e}")

                elif msg_type == "answer_request":
                    question = payload.get("question", "").strip()
                    image = payload.get("image")
                    await self._handle_answer_request(session, question, image=image)

                elif msg_type == "clear_transcript":
                    session.transcript_history.clear()

                elif msg_type == "stop_interview":
                    await self.finalize_session(session)
                    break

                elif msg_type == "ping":
                    # Send pong & timer update
                    elapsed = int((datetime.now(timezone.utc) - session.started_at).total_seconds()) if session.is_active else 0
                    bal = CreditService.get_user_balance(session.user_id, access_token=session.access_token, email=session.email)
                    remaining = max(0, bal["remaining_seconds"] - elapsed)
                    await session.send_json({"type": "pong"})
                    if session.is_active:
                        await session.send_json({
                            "type": "timer_update",
                            "elapsed_seconds": elapsed,
                            "remaining_seconds": remaining
                        })

                else:
                    await session.send_json({
                        "type": "error",
                        "code": "UNKNOWN_EVENT",
                        "message": f"Unknown event type: '{msg_type}'"
                    })

    async def _handle_start(
        self,
        session: InterviewSession,
        company: str = "",
        role_description: str = "",
        resume_summary: str = "",
    ):
        async with session.lock:
            if session.is_active:
                await session.send_json({
                    "type": "error",
                    "code": "ALREADY_STARTED",
                    "message": "Interview session is already active."
                })
                return

            bal = CreditService.get_user_balance(session.user_id, access_token=session.access_token, email=session.email)
            if bal["remaining_seconds"] <= 0:
                await session.send_json({
                    "type": "error",
                    "code": "NO_CREDITS",
                    "message": "Insufficient credits to start interview."
                })
                return

            # Store compact interview context once on the session
            ctx_parts = []
            if resume_summary and resume_summary.strip():
                ctx_parts.append(resume_summary.strip()[:2000])
            else:
                if company and company.strip():
                    ctx_parts.append(f"Target Company: {company.strip()[:120]}")
                if role_description and role_description.strip():
                    ctx_parts.append(f"Role Description: {role_description.strip()[:800]}")
            session.interview_context = "\n".join(ctx_parts)[:2000] if ctx_parts else None

            session.started_at = datetime.now(timezone.utc)
            session.is_active = True

            # Start Deepgram streaming
            session.deepgram_service = DeepgramStreamService(session.on_deepgram_transcript)
            await session.deepgram_service.start()

            await session.send_json({
                "type": "interview_started",
                "session_id": session.session_id,
                "started_at": session.started_at.isoformat(),
                "remaining_seconds": bal["remaining_seconds"]
            })

    async def _handle_answer_request(self, session: InterviewSession, question: str, image: Optional[str] = None):
        if not session.is_active:
            await session.send_json({
                "type": "error",
                "code": "SESSION_INACTIVE",
                "message": "Cannot request answer on an inactive interview session."
            })
            return

        if not question and not image:
            await session.send_json({
                "type": "error",
                "code": "INVALID_QUESTION",
                "message": "Question or screenshot cannot be empty."
            })
            return

        async with session.lock:
            if session.answer_generation_in_progress:
                await session.send_json({
                    "type": "error",
                    "code": "ANSWER_IN_PROGRESS",
                    "message": "An answer is already being generated."
                })
                return
            session.answer_generation_in_progress = True

        # Send answer_start
        await session.send_json({"type": "answer_start"})

        try:
            # Context from recent transcript lines (exclude the question itself to avoid LLM repetition)
            context_str = None
            if session.transcript_history and not image:
                # Filter out lines that are part of the current question to avoid feeding the same text twice
                q_lower = effective_q.lower().strip()
                ctx_lines = [
                    line for line in session.transcript_history[-10:]
                    if line.strip().lower() not in q_lower
                ]
                context_str = "\n".join(ctx_lines) if ctx_lines else None

            # Stream response chunks from LLM
            effective_q = question or "Please analyze the screen problem and provide the solution."
            async for chunk in LLMService.generate_answer_stream(
                question=effective_q,
                context=context_str,
                image_base64=image,
                interview_context=session.interview_context,
            ):
                await session.send_json({
                    "type": "answer_chunk",
                    "text": chunk
                })

            # Send answer_complete
            await session.send_json({"type": "answer_complete"})

            # Clear transcript history after answering so it doesn't taint future answers
            session.transcript_history.clear()
        except Exception as e:
            await session.send_json({
                "type": "error",
                "code": "LLM_ERROR",
                "message": f"Failed to generate answer: {str(e)}"
            })
        finally:
            async with session.lock:
                session.answer_generation_in_progress = False

    async def finalize_session(self, session: InterviewSession):
        """
        Idempotently ends session, calculates actual server elapsed time,
        and atomically deducts credits.
        """
        async with session.lock:
            if session.is_finalized:
                return
            session.is_finalized = True
            session.is_active = False

        # Stop Deepgram stream
        if session.deepgram_service:
            await session.deepgram_service.stop()
            session.deepgram_service = None

        # Calculate server elapsed time
        now = datetime.now(timezone.utc)
        elapsed_seconds = max(0, int((now - session.started_at).total_seconds()))

        # Deduct credits atomically
        remaining_seconds, remaining_minutes = await CreditService.deduct_credits(
            user_id=session.user_id,
            seconds_to_deduct=elapsed_seconds,
            reference_id=session.session_id,
            description=f"Interview session ({elapsed_seconds} seconds)",
            access_token=session.access_token,
            email=session.email
        )

        await session.send_json({
            "type": "interview_ended",
            "session_id": session.session_id,
            "elapsed_seconds": elapsed_seconds,
            "remaining_seconds": remaining_seconds,
            "remaining_minutes": remaining_minutes
        })


interview_manager = InterviewManager()

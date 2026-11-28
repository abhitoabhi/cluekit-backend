from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional
from fastapi import FastAPI, WebSocket, Query, WebSocketDisconnect, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

from app.core.config import settings
from app.core.auth import verify_ws_token, AuthError
from app.api.routes.health import router as health_router
from app.api.routes.credits import router as credits_router
from app.api.routes.payments import router as payments_router
from app.api.routes.interview import router as interview_router
from app.websocket.interview_manager import interview_manager


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup logging
    print(f"[ClueKit Backend] Started in {settings.ENVIRONMENT} mode.")
    yield
    print("[ClueKit Backend] Shutting down.")


app = FastAPI(
    title=settings.PROJECT_NAME,
    description="ClueKit AI Technical Interview Copilot Backend",
    version="1.0.0",
    lifespan=lifespan
)

# CORS Middleware Setup
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS if isinstance(settings.CORS_ORIGINS, list) else ["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Include REST Routes
app.include_router(health_router, prefix="/api")
app.include_router(credits_router, prefix="/api")
app.include_router(payments_router, prefix="/api")
app.include_router(interview_router, prefix="/api")

_CREDITS_HTML = Path(__file__).resolve().parent / "static" / "credits.html"
_DESKTOP_CALLBACK_HTML = Path(__file__).resolve().parent / "static" / "desktop_callback.html"


@app.get("/auth/desktop-callback", include_in_schema=False)
async def serve_desktop_auth_callback():
    return FileResponse(_DESKTOP_CALLBACK_HTML)


@app.get("/", include_in_schema=False)
@app.get("/credits", include_in_schema=False)
@app.get("/checkout", include_in_schema=False)
@app.get("/dashboard", include_in_schema=False)
@app.get("/terms", include_in_schema=False)
@app.get("/privacy", include_in_schema=False)
@app.get("/refund-policy", include_in_schema=False)
@app.get("/contact", include_in_schema=False)
@app.get("/download", include_in_schema=False)
async def serve_credits_page():
    return FileResponse(_CREDITS_HTML)


@app.websocket("/ws/interview")
async def websocket_interview_endpoint(
    websocket: WebSocket,
    token: Optional[str] = Query(None)
):
    """
    WebSocket endpoint for live technical interview sessions.
    Authenticate connection via Supabase access token query parameter:
    ws://localhost:8000/ws/interview?token=<SUPABASE_JWT_ACCESS_TOKEN>
    """
    auth_token = token
    if not auth_token:
        headers = dict(websocket.headers)
        auth_header = headers.get("authorization", "")
        if auth_header.lower().startswith("bearer "):
            auth_token = auth_header[7:].strip()

    if not auth_token:
        await websocket.accept()
        await websocket.send_json({
            "type": "error",
            "code": "UNAUTHORIZED",
            "message": "Missing Supabase authentication token."
        })
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return

    try:
        user = verify_ws_token(auth_token)
        user_id = user["user_id"]
        email = user.get("email")
        user_metadata = user.get("claims", {}).get("user_metadata")
    except AuthError as e:
        await websocket.accept()
        await websocket.send_json({
            "type": "error",
            "code": e.code,
            "message": e.message
        })
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return

    # Pass connection to interview session manager with user's access token, email, and metadata
    await interview_manager.handle_websocket(
        websocket=websocket,
        user_id=user_id,
        access_token=auth_token,
        email=email,
        user_metadata=user_metadata
    )

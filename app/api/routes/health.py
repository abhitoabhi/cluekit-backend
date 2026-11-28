from datetime import datetime, timezone
from fastapi import APIRouter
from app.models.schemas import HealthResponse

router = APIRouter(tags=["Health"])


@router.get("/health", response_model=HealthResponse)
async def health_check():
    """
    Public health check endpoint.
    """
    return HealthResponse(
        status="ok",
        service="cluekit-backend",
        timestamp=datetime.now(timezone.utc).isoformat()
    )

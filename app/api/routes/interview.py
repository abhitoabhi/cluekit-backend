from typing import Dict, Any, Optional
from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.core.auth import get_current_user
from app.services.llm_service import LLMService

router = APIRouter(prefix="/interview", tags=["Interview"])


class PrepareContextRequest(BaseModel):
    company: str = ""
    role_description: str = ""
    resume_text: Optional[str] = None
    resume_base64: Optional[str] = None
    resume_mime_type: Optional[str] = None


class PrepareContextResponse(BaseModel):
    summary: str
    char_count: int


@router.post("/prepare-context", response_model=PrepareContextResponse)
async def prepare_interview_context(
    payload: PrepareContextRequest,
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    """
    Summarizes company, role description, and uploaded resume once before
    starting the interview so live answer prompts remain compact and fast.
    """
    summary = await LLMService.summarize_resume_context(
        company=payload.company,
        role_description=payload.role_description,
        resume_text=payload.resume_text,
        resume_base64=payload.resume_base64,
        resume_mime_type=payload.resume_mime_type,
    )
    return PrepareContextResponse(summary=summary, char_count=len(summary))

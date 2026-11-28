import base64
from typing import Dict, Any, Optional
from fastapi import HTTPException, status
from google import genai
from app.core.config import settings
from app.core.database import get_supabase_admin


class AIService:
    @staticmethod
    def _get_user_context_prompt(user_id: str) -> str:
        """
        Retrieves user's active resume and custom instructions to inject into system prompt.
        """
        try:
            supabase = get_supabase_admin()
            res = supabase.table("user_contexts").select("*").eq("user_id", user_id).eq("is_active", True).execute()
            if res.data and len(res.data) > 0:
                ctx = res.data[0]
                context_str = ""
                if ctx.get("resume_text"):
                    context_str += f"\n\n[CANDIDATE RESUME / EXPERIENCE]:\n{ctx['resume_text']}"
                if ctx.get("job_description"):
                    context_str += f"\n\n[TARGET JOB DESCRIPTION]:\n{ctx['job_description']}"
                if ctx.get("custom_instructions"):
                    context_str += f"\n\n[USER CUSTOM GUIDELINES]:\n{ctx['custom_instructions']}"
                return context_str
        except Exception:
            pass
        return ""

    @staticmethod
    def generate_answer(user_id: str, question: Optional[str], context_text: Optional[str]) -> str:
        """
        Invokes Gemini API on the backend to answer interview questions.
        Keeps GEMINI_API_KEY secure on server.
        """
        if not question and not context_text:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="No question or transcript context provided."
            )

        question_text = question or (context_text.split("\n")[-1] if context_text else "interview question")
        user_profile_context = AIService._get_user_context_prompt(user_id)

        system_instruction = (
            "You are an elite AI technical interview copilot assisting a candidate live in a real job interview.\n\n"
            "GUIDELINES FOR YOUR RESPONSE:\n"
            "1. ALL answers MUST be 'interview-friendly' — phrased exactly as the candidate should speak out loud to an interviewer.\n"
            "2. IF THE QUESTION IS A CODING / ALGORITHM / LEETCODE QUESTION:\n"
            "   - **Approach (What to Say)**: Give a clear, concise verbal summary of the approach to explain to the interviewer.\n"
            "   - **Code Solution**: Provide a clean, production-ready code block in Markdown.\n"
            "   - **Complexity Analysis**: Explicitly list:\n"
            "     - **Time Complexity**: O(...) with brief reason.\n"
            "     - **Space Complexity**: O(...) with brief reason.\n"
            "3. IF IT IS A CONCEPTUAL / SYSTEM DESIGN / BEHAVIORAL QUESTION:\n"
            "   - Provide a direct, highly structured, professional verbal answer (3-5 sentences) ready to speak out loud.\n"
            "4. CRITICAL: Zero conversational filler ('Great question', 'Sure, here is...'). Start immediately with the direct answer."
            f"{user_profile_context}"
        )

        prompt_content = f"Interview question: \"{question_text}\""
        if context_text:
            prompt_content += f"\n\nRecent Transcript Context:\n{context_text}"

        if not settings.GEMINI_API_KEY or settings.GEMINI_API_KEY == "mock_gemini_key":
            return (
                "**Approach**: Explain that you iterate through the elements while keeping track of current counts or state.\n\n"
                "```python\ndef solution(nums):\n    return sum(nums)\n```\n\n"
                "**Complexity**:\n- **Time Complexity**: O(N) linear scan.\n- **Space Complexity**: O(1) constant memory."
            )

        try:
            client = genai.Client(api_key=settings.GEMINI_API_KEY)
            response = client.models.generate_content(
                model="gemini-2.5-flash",
                contents=prompt_content,
                config={
                    "system_instruction": system_instruction,
                    "max_output_tokens": 2048,
                }
            )
            return response.text
        except Exception as e:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Gemini AI processing error: {str(e)}"
            )

    @staticmethod
    def analyze_screenshot(user_id: str, image_base64: str) -> str:
        """
        Invokes Gemini Vision on the backend to analyze live desktop screenshots.
        """
        if not image_base64:
            raise HTTPException(status_code=400, detail="Missing screenshot image data.")

        user_profile_context = AIService._get_user_context_prompt(user_id)
        
        system_instruction = (
            "You are an elite AI technical interview copilot analyzing screen captures for a live job candidate.\n\n"
            "GUIDELINES FOR YOUR RESPONSE:\n"
            "1. ALL answers MUST be 'interview-friendly' — phrased exactly as the candidate should speak out loud to an interviewer.\n"
            "2. IF THE SCREENSHOT CONTAINS A CODING / LEETCODE QUESTION:\n"
            "   - **Approach (What to Say)**: Give a clear, concise verbal summary of the approach to explain to the interviewer.\n"
            "   - **Code Solution**: Provide a clean, production-ready code block in Markdown.\n"
            "   - **Complexity Analysis**: Explicitly list:\n"
            "     - **Time Complexity**: O(...) with brief reason.\n"
            "     - **Space Complexity**: O(...) with brief reason.\n"
            "3. IF IT CONTAINS A MULTIPLE-CHOICE OR CONCEPTUAL QUESTION:\n"
            "   - State the correct answer clearly and provide a concise verbal explanation to speak out loud.\n"
            "4. CRITICAL: Zero preamble or filler. Give the direct solution immediately."
            f"{user_profile_context}"
        )

        if not settings.GEMINI_API_KEY or settings.GEMINI_API_KEY == "mock_gemini_key":
            return (
                "**Solution**: Based on the captured screen problem:\n\n"
                "```python\ndef solve_problem(grid):\n    return True\n```\n\n"
                "**Time Complexity**: O(R * C)\n**Space Complexity**: O(1)"
            )

        try:
            # Strip data URI header if present
            if "," in image_base64:
                image_base64 = image_base64.split(",")[1]

            image_bytes = base64.b64decode(image_base64)

            client = genai.Client(api_key=settings.GEMINI_API_KEY)
            response = client.models.generate_content(
                model="gemini-2.5-flash",
                contents=[
                    genai.types.Part.from_bytes(
                        data=image_bytes,
                        mime_type="image/png"
                    ),
                    "Analyze this screenshot. If it contains an interview question, coding problem, or multiple choice question, provide the direct, complete solution."
                ],
                config={
                    "system_instruction": system_instruction,
                    "max_output_tokens": 2048,
                }
            )
            return response.text
        except Exception as e:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Gemini Vision processing error: {str(e)}"
            )

    @staticmethod
    def get_stt_token(user_id: str) -> Dict[str, Any]:
        """
        Returns speech-to-text API token for Deepgram.
        """
        return {
            "token": settings.DEEPGRAM_API_KEY,
            "expires_in": 3600
        }

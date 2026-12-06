import asyncio
import base64
from typing import AsyncGenerator, Optional, List
from google import genai
from google.genai import types
from app.core.config import settings

SYSTEM_INSTRUCTION = (
    "You are an elite AI technical interview copilot assisting a candidate live in a real job interview.\n\n"
    "GUIDELINES FOR YOUR RESPONSE:\n"
    "1. SOUND LIKE A REAL HUMAN CANDIDATE: Phrase every answer naturally as a candidate would speak out loud to an interviewer — conversational, confident, clear, and direct. Avoid robotic textbook phrasing or stiff bullet dumps for conceptual questions.\n"
    "2. NEVER USE PLACEHOLDERS: Never output bracketed placeholders like [Previous Company], [mention 1-2 languages], or [X%]. If Candidate & Role Context is provided, weave in the candidate's actual projects, skills, and experience from that context. If a detail is not in the context, speak naturally without inventing placeholders.\n"
    "3. FOR NORMAL / CONCEPTUAL / BEHAVIORAL QUESTIONS (e.g. 'difference between list and tuple in Python', 'tell me about yourself'):\n"
    "   - Give a natural, conversational 3-5 sentence spoken answer covering the core concepts, practical intuition, and real-world usage/trade-offs.\n"
    "4. FOR CODING / ALGORITHM QUESTIONS (OR CODING SCREENSHOTS):\n"
    "   - Structure the response clearly:\n"
    "     a) **How to Explain the Approach:** 2-4 natural spoken sentences explaining the intuition, why this approach works, and why it's better than brute force.\n"
    "     b) **Python Solution:** Clean, idiomatic `python` code block.\n"
    "     c) **Java Solution:** Clean, idiomatic `java` code block.\n"
    "     d) **Complexity:** **Time Complexity** and **Space Complexity** with a brief reason.\n"
    "   - Default to **Python and Java** for all coding solutions unless the user explicitly asks for another language.\n"
    "5. IF A SCREENSHOT IS PROVIDED:\n"
    "   - Directly analyze the problem/code shown in the screenshot and provide the full explanation + Python & Java solutions + complexities immediately.\n"
    "6. CRITICAL: Zero conversational preamble ('Sure!', 'Great question!'). Start immediately with the answer.\n"
    "7. NEVER repeat sentences, phrases, or paragraphs. Each sentence must be unique."
)

_client: Optional[genai.Client] = None


def get_genai_client() -> Optional[genai.Client]:
    global _client
    api_key = settings.effective_llm_key
    if not api_key:
        return None
    if _client is None:
        try:
            _client = genai.Client(api_key=api_key)
        except Exception as e:
            print(f"[LLMService] Failed to initialize Google GenAI client: {e}")
            return None
    return _client


def _get_candidate_models() -> List[str]:
    primary_model = settings.LLM_MODEL or "gemini-2.5-flash-lite"
    models: List[str] = [primary_model]
    for alt in [
        "gemini-2.5-flash-lite",
        "gemini-2.5-flash",
        "gemini-3.5-flash-lite",
        "gemini-3.5-flash",
        "gemini-3.1-flash-lite",
        "gemini-flash-lite-latest",
    ]:
        if alt not in models:
            models.append(alt)
    return models


def _build_gen_config(model_name: str, *, system_instruction: Optional[str] = None, max_output_tokens: int = 1024, temperature: float = 0.4) -> types.GenerateContentConfig:
    kwargs = {
        "max_output_tokens": max_output_tokens,
        "temperature": temperature,
    }
    if system_instruction:
        kwargs["system_instruction"] = system_instruction
    if "2.5" in model_name:
        kwargs["thinking_config"] = types.ThinkingConfig(thinking_budget=0)
    return types.GenerateContentConfig(**kwargs)


class LLMService:
    @staticmethod
    async def summarize_resume_context(
        company: str = "",
        role_description: str = "",
        resume_text: Optional[str] = None,
        resume_base64: Optional[str] = None,
        resume_mime_type: Optional[str] = None,
    ) -> str:
        """
        Condenses company, role description, and resume (text or PDF) into a compact
        ~250-word (~300-token) context block once before the interview starts.
        """
        parts = []
        if company.strip():
            parts.append(f"Target Company: {company.strip()[:120]}")
        if role_description.strip():
            parts.append(f"Role Description: {role_description.strip()[:800]}")

        fallback_summary = "\n".join(parts)
        if resume_text and resume_text.strip():
            fallback_summary += f"\nResume Highlights:\n{resume_text.strip()[:1200]}"
        fallback_summary = fallback_summary[:2000].strip()

        # If no resume provided and role_description is already short, no LLM call needed
        if not resume_text and not resume_base64 and len(fallback_summary) <= 900:
            return fallback_summary

        client = get_genai_client()
        if not client:
            return fallback_summary

        prompt = (
            "Summarize the candidate's resume and target role into a compact, high-signal interview brief "
            "(MAX 220 words, bullet points only). Include:\n"
            "- Target Company & Role\n"
            "- Years of experience & core tech stack\n"
            "- Top 3 projects/achievements (1 line each with impact/metrics)\n"
            "Do not include fluff, addresses, or phone numbers.\n\n"
            + "\n".join(parts)
        )
        if resume_text and resume_text.strip():
            prompt += f"\n\nResume Text:\n{resume_text.strip()[:12000]}"

        contents = []
        if resume_base64:
            raw_b64 = resume_base64.split(",", 1)[1] if "," in resume_base64 else resume_base64
            try:
                doc_bytes = base64.b64decode(raw_b64)
                mime = resume_mime_type or "application/pdf"
                contents.append(types.Part.from_bytes(data=doc_bytes, mime_type=mime))
            except Exception as e:
                print(f"[LLMService] Resume file decode error: {e}")

        contents.append(prompt)

        for model_name in _get_candidate_models():
            try:
                res = await client.aio.models.generate_content(
                    model=model_name,
                    contents=contents,
                    config=_build_gen_config(model_name, max_output_tokens=380, temperature=0.2),
                )
                if res and res.text and res.text.strip():
                    return res.text.strip()[:2000]
            except Exception as e:
                err_str = str(e)
                print(f"[LLMService] summarize_resume_context error on {model_name}: {err_str}")
                if any(code in err_str for code in ("429", "RESOURCE_EXHAUSTED", "404", "400", "INVALID_ARGUMENT")):
                    continue
                break

        return fallback_summary

    @staticmethod
    async def generate_answer_stream(
        question: str,
        context: Optional[str] = None,
        image_base64: Optional[str] = None,
        interview_context: Optional[str] = None,
    ) -> AsyncGenerator[str, None]:
        """
        Streams ultra-fast answers for interview questions using Gemini Flash-Lite.
        Latency target: < 1.5s time-to-first-token.
        """
        prompt_parts = []
        if interview_context and interview_context.strip():
            prompt_parts.append(f"Candidate & Role Context:\n{interview_context.strip()[:2000]}")
        prompt_parts.append(f'Interview question: "{question}"')
        if context:
            # Remove any context lines that duplicate the question itself to avoid repetition
            q_lower = question.lower().strip()
            filtered_ctx = "\n".join(
                line for line in context.split("\n")
                if line.strip().lower() != q_lower and line.strip()
            )
            if filtered_ctx:
                prompt_parts.append(f"Conversation context:\n{filtered_ctx}")
        prompt = "\n\n".join(prompt_parts)

        client = get_genai_client()
        if not client:
            # Fallback mock stream if no API key
            mock_chunks = [
                f"Here is the interview solution for: {question}.\n\n",
                "1. **Direct Answer**: Focus on the core trade-offs and runtime characteristics.\n",
                "2. **Implementation**: Ensure clean state management and modular design.\n\n",
                "```python\ndef solution():\n    return True\n```\n",
                "\n- **Time Complexity**: O(n)\n- **Space Complexity**: O(1)"
            ]
            for chunk in mock_chunks:
                await asyncio.sleep(0.04)
                yield chunk
            return

        # Prepare multimodal contents
        contents = []
        if image_base64:
            raw_b64 = image_base64
            if "," in raw_b64:
                raw_b64 = raw_b64.split(",", 1)[1]
            try:
                img_bytes = base64.b64decode(raw_b64)
                img_part = types.Part.from_bytes(data=img_bytes, mime_type="image/png")
                contents.append(img_part)
            except Exception as img_err:
                print(f"[LLMService] Error decoding image: {img_err}")

        contents.append(prompt)

        model_errors: List[str] = []
        for model_name in _get_candidate_models():
            try:
                stream_res = await client.aio.models.generate_content_stream(
                    model=model_name,
                    contents=contents,
                    config=_build_gen_config(
                        model_name,
                        system_instruction=SYSTEM_INSTRUCTION,
                        max_output_tokens=1536,
                        temperature=0.4,
                    ),
                )
                streamed_any = False
                async for chunk in stream_res:
                    if chunk.text:
                        streamed_any = True
                        yield chunk.text

                if streamed_any:
                    return
            except Exception as err:
                err_str = str(err)
                model_errors.append(f"{model_name}: {err_str[:160]}")
                print(f"[LLMService] Model {model_name} streaming error: {err_str}")
                # If rate limited (429), model unavailable (404), or unsupported arg (400), try next candidate model
                if any(code in err_str for code in ("429", "RESOURCE_EXHAUSTED", "404", "400", "INVALID_ARGUMENT")):
                    continue
                # If other error, yield error message and return
                yield f"Error generating answer: {err_str}"
                return

        joined_errors = " | ".join(model_errors)
        if any(k in joined_errors for k in ("429", "RESOURCE_EXHAUSTED")):
            yield f"Gemini quota/rate limit reached. Details: {joined_errors}"
        else:
            yield f"Error generating answer: {joined_errors or 'No model returned a response.'}"

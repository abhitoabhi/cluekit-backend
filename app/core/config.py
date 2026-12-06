import os
from typing import List, Union
from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    PROJECT_NAME: str = "ClueKit AI Backend"
    ENVIRONMENT: str = "development"

    # Supabase Configuration
    SUPABASE_URL: str = ""
    SUPABASE_ANON_KEY: str = ""
    SUPABASE_SECRET_KEY: str = ""
    SUPABASE_SERVICE_ROLE_KEY: str = ""  # alias/fallback
    SUPABASE_JWT_SECRET: str = ""

    # Deepgram Configuration
    DEEPGRAM_API_KEY: str = ""

    # LLM Configuration
    LLM_API_KEY: str = ""
    GEMINI_API_KEY: str = ""  # alias/fallback
    LLM_MODEL: str = "gemini-2.5-flash-lite"

    # Payment Configuration
    PRICE_PER_MINUTE_INR: float = 10.0
    RAZORPAY_KEY_ID: str = ""
    RAZORPAY_KEY_SECRET: str = ""
    RAZORPAY_WEBHOOK_SECRET: str = ""

    # Session Configuration
    HEARTBEAT_TIMEOUT_SECONDS: int = 45
    HEARTBEAT_INTERVAL_SECONDS: int = 15

    # CORS Configuration
    CORS_ORIGINS: Union[List[str], str] = [
        "http://localhost:3000",
        "http://localhost:5173",
        "http://localhost:8000",
        "app://.",
        "cluekit://*",
        "*"
    ]

    @property
    def effective_supabase_key(self) -> str:
        return self.SUPABASE_SECRET_KEY or self.SUPABASE_SERVICE_ROLE_KEY or ""

    @property
    def effective_llm_key(self) -> str:
        raw = self.LLM_API_KEY or self.GEMINI_API_KEY or ""
        return raw.strip().strip('"').strip("'")

    @field_validator("CORS_ORIGINS", mode="before")
    @classmethod
    def assemble_cors_origins(cls, v: Union[str, List[str]]) -> List[str]:
        if isinstance(v, str) and not v.startswith("["):
            return [i.strip() for i in v.split(",") if i.strip()]
        elif isinstance(v, list):
            return v
        return ["*"]

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore"
    )


settings = Settings()

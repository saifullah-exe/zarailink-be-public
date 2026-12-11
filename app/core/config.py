from typing import Optional
from pydantic_settings import BaseSettings
from functools import lru_cache


class Settings(BaseSettings):
    # Supabase
    supabase_url: str
    supabase_anon_key: str
    supabase_service_role_key: str

    # Database
    database_url: str

    # Redis (Upstash) — REST SDK (used)
    upstash_redis_rest_url: str
    upstash_redis_rest_token: str

    # Redis (Upstash) — Legacy TCP (unused, kept optional for backward compat)
    redis_url: Optional[str] = None
    redis_password: Optional[str] = None

    # Cloudinary
    cloudinary_cloud_name: str
    cloudinary_api_key: str
    cloudinary_api_secret: str

    # Groq (disease context-text LLM wording; optional — endpoint falls back to templates)
    groq_api_key: Optional[str] = None
    groq_model: str = "openai/gpt-oss-120b"  # llama-3.3-70b-versatile now 404s (model_not_found) for our key

    # Firebase Cloud Messaging (optional — push is a no-op when unset). The whole service-account
    # JSON (Firebase console -> Project settings -> Service accounts -> Generate new private key) on one line.
    firebase_service_account_json: Optional[str] = None

    # Vercel Cron bearer secret for /market-insights/cron/* (optional — those routes return 503 when unset)
    cron_secret: Optional[str] = None

    # ZaraiDost model (2026-12-04): Google Gemini free tier through its OpenAI-compatible API, the brain
    # (app/zarai_brain) runs in-process. Comma-separated keys: one out of quota / busy is skipped.
    # Unset -> the older proxy to a self-hosted brain below.
    gemini_api_keys: Optional[str] = None
    zarai_llm_model: str = "gemini-3.1-flash-lite"

    # ZaraiDost brain (self-hosted zarai_brain behind a tunnel; optional — /advisory/chat returns 503 when unset)
    zarai_brain_url: Optional[str] = None
    zarai_brain_key: Optional[str] = None
    zarai_brain_timeout_s: float = 25.0  # frontend contract: 503 within ~26 s; Vercel Hobby allows 300 s

    # App
    app_env: str = "development"
    secret_key: str

    class Config:
        env_file = ".env"
        case_sensitive = False


@lru_cache()
def get_settings() -> Settings:
    return Settings()

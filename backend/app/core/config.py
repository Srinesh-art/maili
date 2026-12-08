from functools import lru_cache
from typing import Literal
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # Application
    app_name: str = "AIC RAISE Executive Email Intelligence"
    app_env: Literal["development", "staging", "production", "test"] = "development"
    debug: bool = False
    secret_key: str = Field(default="dev-only-insecure-secret-key-replace-in-prod")
    encryption_key: str = Field(default="")
    access_token_expire_minutes: int = 480
    allowed_origins: str = "http://localhost:3000"

    # Initial Administrator / CEO Bootstrap (No hardcoded default passwords)
    initial_admin_email: str = ""
    initial_admin_password: str = ""
    initial_ceo_email: str = "ceo@aicraise.org"
    initial_ceo_name: str = "CEO - AIC RAISE"
    initial_ceo_password: str = ""

    # Database
    database_url: str = "sqlite+aiosqlite:///./aicraise_dev.db"
    database_sync_url: str = "sqlite:///./aicraise_dev.db"

    # Redis & Celery
    redis_url: str = "redis://localhost:6379/0"
    celery_broker_url: str = "redis://localhost:6379/1"
    celery_result_backend: str = "redis://localhost:6379/2"
    celery_enabled: bool = False

    # Integration Mode
    ai_provider: Literal["mock", "openai", "anthropic", "gemini"] = "mock"

    # Google Calendar OAuth 2.0
    google_client_id: str = ""
    google_client_secret: str = ""
    google_redirect_uri: str = "http://localhost:8000/api/v1/integrations/google/callback"
    google_scopes: str = (
        "https://www.googleapis.com/auth/calendar.readonly "
        "https://www.googleapis.com/auth/calendar.events"
    )

    # Gmail OAuth 2.0 & Pub/Sub (Minimum readonly + compose scopes; isolated from Calendar)
    gmail_redirect_uri: str = "http://localhost:8000/api/v1/integrations/gmail/callback"
    gmail_scopes: str = (
        "https://www.googleapis.com/auth/gmail.readonly "
        "https://www.googleapis.com/auth/gmail.compose"
    )
    gmail_pubsub_topic: str = ""
    gmail_pubsub_audience: str = ""
    gmail_pubsub_service_account_email: str = ""

    # AI Provider
    ai_model: str = "gpt-4o-mini"
    openai_api_key: str = ""
    anthropic_api_key: str = ""
    gemini_api_key: str = ""

    # Dashboard
    dashboard_public_url: str = "http://localhost:3000"

    @property
    def cors_origins(self) -> list[str]:
        return [o.strip() for o in self.allowed_origins.split(",") if o.strip()]

    @property
    def is_google_configured(self) -> bool:
        return bool(self.google_client_id and self.google_client_secret)


@lru_cache
def get_settings() -> Settings:
    return Settings()

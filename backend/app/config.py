import logging
from pydantic_settings import BaseSettings

logger = logging.getLogger("franchiseops")
DEFAULT_INSECURE_SECRET = "CHANGE_ME_IN_PRODUCTION_USE_A_LONG_RANDOM_STRING"


class Settings(BaseSettings):
    # App
    APP_NAME: str = "FranchiseOps AI"
    ENV: str = "development"

    # Database & Connection Pooling (ignored on SQLite)
    DATABASE_URL: str = "postgresql+psycopg2://postgres:postgres@localhost:5432/franchiseops"
    DB_POOL_SIZE: int = 10
    DB_MAX_OVERFLOW: int = 20
    DB_POOL_TIMEOUT: int = 30
    DB_POOL_RECYCLE: int = 1800
    DB_CONNECT_TIMEOUT: int = 10

    # Background Scheduler (disable on extra API workers when running a dedicated scheduler worker)
    SCHEDULER_ENABLED: bool = True

    # Logging
    LOG_FORMAT: str = "text"  # text | json
    LOG_LEVEL: str = "INFO"

    # Auth
    SECRET_KEY: str = DEFAULT_INSECURE_SECRET
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60 * 8  # 8 hours

    # CORS & URLs
    FRONTEND_URL: str = "http://localhost:5173"
    FRONTEND_ORIGINS: list[str] = [
        "http://localhost:5173",   # Vite dev server
        "http://localhost:3000",
    ]

    # Real-time WebSocket broker (optional Redis Pub/Sub for multi-worker fan-out)
    REALTIME_BROKER_MODE: str = "memory"  # memory | redis
    REDIS_URL: str = ""
    REDIS_CHANNEL: str = "franchiseops:realtime:events"

    # Phase 4.8: Provider-neutral Reasoning / LLM Controls (deterministic-first)
    LLM_PROVIDER_MODE: str = "disabled"  # disabled | external (never sends requests when disabled)
    LLM_PROVIDER_NAME: str = "none"
    LLM_MODEL_NAME: str = ""
    LLM_TIMEOUT_SECONDS: int = 15
    LLM_MAX_RETRIES: int = 1
    LLM_DAILY_TOKEN_BUDGET: int = 0

    # Phase 4.8.6: Controlled Autonomy (human approval authoritative by default)
    AUTONOMY_MODE: str = "advisory"  # advisory | approval_required | restricted_low_risk_auto

    # Email (optional — password reset falls back to returning the token
    # directly in the API response only outside production when unconfigured)
    SMTP_HOST: str = ""
    SMTP_PORT: int = 587
    SMTP_USERNAME: str = ""
    SMTP_PASSWORD: str = ""
    SMTP_FROM_EMAIL: str = "no-reply@franchiseops.ai"
    SMTP_USE_TLS: bool = True

    @property
    def email_configured(self) -> bool:
        return bool(self.SMTP_HOST and self.SMTP_USERNAME and self.SMTP_PASSWORD)

    @property
    def is_production(self) -> bool:
        return self.ENV.lower() == "production"

    class Config:
        env_file = ".env"


settings = Settings()

if settings.is_production and (
    not settings.SECRET_KEY
    or settings.SECRET_KEY == DEFAULT_INSECURE_SECRET
    or settings.SECRET_KEY.startswith("replace-this-")
    or len(settings.SECRET_KEY) < 32
):
    raise RuntimeError(
        "Unsafe SECRET_KEY configured for production. Set a strong random SECRET_KEY (>= 32 chars) in environment."
    )
elif settings.SECRET_KEY == DEFAULT_INSECURE_SECRET and settings.ENV.lower() != "test":
    logger.warning("Using default insecure SECRET_KEY. Set SECRET_KEY in .env before deploying.")

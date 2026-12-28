from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


BASE_DIR = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):

    APP_NAME: str = "AI Courtroom"
    APP_ENV: str = "development"
    DEBUG: bool = True

    OPENAI_API_KEY: str
    OPENAI_MODEL: str = "gpt-4.1-mini"

    # ------------------------------------------------------------------
    # Module 13 – production readiness. Every default below preserves the
    # behaviour the application had before these settings existed.
    # ------------------------------------------------------------------

    # Databases (paths are relative to the process working directory,
    # exactly as the previously hardcoded values were).
    DATABASE_URL: str = "sqlite+aiosqlite:///./courtroom.db"
    CHECKPOINT_DATABASE: str = "./courtroom_checkpoints.db"
    # SQL statement logging (previously always on). Off by default because
    # it logs bound parameters, which include evidence and prompt text.
    DATABASE_ECHO: bool = False
    # How long SQLite waits for a lock before raising "database is locked".
    SQLITE_BUSY_TIMEOUT_SECONDS: float = 5.0
    # WAL lets the SSE readers run concurrently with trial writers.
    # Set to an empty string to leave the journal mode untouched.
    SQLITE_JOURNAL_MODE: str = "WAL"

    # Retry policy for transient database failures (locks, busy).
    DB_RETRY_ATTEMPTS: int = 3
    DB_RETRY_BASE_DELAY_SECONDS: float = 0.1
    DB_RETRY_MAX_DELAY_SECONDS: float = 2.0

    # OpenAI client. Retries, exponential backoff, jitter and Retry-After
    # handling are performed by the OpenAI SDK itself.
    OPENAI_MAX_RETRIES: int = 2
    OPENAI_TIMEOUT_SECONDS: float = 30.0
    # Optional cap on completion tokens per request (None = provider default).
    OPENAI_MAX_COMPLETION_TOKENS: int | None = None

    # Maximum concurrent LLM requests per application process.
    LLM_MAX_CONCURRENCY: int = 4
    # Requests whose estimated input exceeds this are rejected, never
    # truncated. The estimate is approximate (about 4 characters per token).
    LLM_MAX_INPUT_TOKENS: int = 120_000
    # Optional pricing (USD per 1M tokens) for the configured model.
    # Cost is only estimated when both values are configured.
    OPENAI_INPUT_COST_PER_1M_TOKENS: float | None = None
    OPENAI_OUTPUT_COST_PER_1M_TOKENS: float | None = None

    # Logging.
    LOG_LEVEL: str = "INFO"
    LOG_FORMAT: str = "text"  # "text" or "json"

    # HTTP.
    CORS_ORIGINS: list[str] = ["http://localhost:5173"]
    MAX_REQUEST_BODY_BYTES: int = 1_048_576

    # Operational endpoints. /api/metrics is disabled unless a key is set,
    # because the API has no user authentication.
    METRICS_API_KEY: SecretStr | None = None

    # Startup recovery. Both are off by default because they are unsafe
    # when several application processes share the same database.
    MARK_ORPHANED_TRIALS_FAILED_ON_STARTUP: bool = False
    CLEANUP_ORPHANED_CHECKPOINTS_ON_STARTUP: bool = False

    model_config = SettingsConfigDict(
        env_file=BASE_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore"
    )

settings = Settings()

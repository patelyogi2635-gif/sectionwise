from functools import lru_cache
from typing import Literal

from pydantic import SecretStr, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", env_ignore_empty=True, extra="ignore"
    )

    app_env: str = "development"
    log_level: str = "INFO"
    allowed_origins: str = "http://localhost:5173"
    admin_api_key: SecretStr

    mongodb_uri: SecretStr
    mongodb_db: str = "sectionwise"
    mongodb_max_pool_size: int = 20
    mongodb_timeout_ms: int = 5000
    health_timeout_seconds: float = 3.0
    http_timeout_seconds: float = 30.0
    http_max_connections: int = 20

    voyage_api_key: SecretStr
    voyage_base_url: str = "https://ai.mongodb.com/v1"
    dense_model: str = "voyage-4"
    dense_dimensions: int = 1024
    voyage_rpm: int = 3
    voyage_tpm: int = 10000
    voyage_batch_tokens: int = 3000
    search_variant: str = "prefix"
    rerank_enabled: bool = False
    rerank_model: str = "rerank-2.5"

    search_top: int = 8
    search_limit: int = 30
    search_candidates: int = 600
    search_max_queries: int = 3
    query_embed_seconds: float = 4.0
    linked_limit: int = 6
    retrieval_token_budget: int = 3000
    section_max_tokens: int = 1200
    weak_search_strength: float | None = None

    chunk_max_tokens: int = 350
    context_max_tokens: int = 80
    index_wait_seconds: int = 600

    model_max_attempts: int = 3
    retry_max_wait_seconds: float = 60.0

    llm_mode: Literal["fake", "live"] = "fake"

    groq_api_key: SecretStr | None = None
    small_model: str = "openai/gpt-oss-20b"
    reasoning_model: str = "openai/gpt-oss-120b"
    reasoning_fallback_model: str = "qwen/qwen3.8-27b"
    groq_rpm: int = 10
    groq_rpd: int = 100
    groq_tpm: int = 8000
    groq_tpd: int = 200000

    gemini_api_key: SecretStr | None = None
    verifier_model: str = "gemini-3.8-flash"
    context_model: str = "gemini-3.5-flash-lite"
    gemini_rpm: int = 5
    gemini_rpd: int = 20

    max_question_chars: int = 2000
    max_active_consultations: int = 4
    max_waiting_consultations: int = 20
    consultation_ttl_hours: int = 24
    consultations_per_hour: int = 10

    rules_reviewed_by: str | None = None

    langfuse_public_key: SecretStr | None = None
    langfuse_secret_key: SecretStr | None = None
    langfuse_base_url: str | None = None


@lru_cache
def get_settings() -> Settings:
    """Read the settings once and keep them for the life of the process.

    Returns:
        The validated settings.

    Raises:
        RuntimeError: A required value is missing or a value has the wrong type. The message
            names the settings and never shows their values.
    """
    try:
        return Settings()
    except ValidationError as error:
        problems = error.errors(include_input=False, include_url=False)
        missing = [str(p["loc"][0]).upper() for p in problems if p["type"] == "missing"]
        invalid = [str(p["loc"][0]).upper() for p in problems if p["type"] != "missing"]
        parts = []
        if missing:
            parts.append(f"Missing required settings: {', '.join(missing)}.")
        if invalid:
            parts.append(f"Settings with an invalid value: {', '.join(invalid)}.")
        raise RuntimeError(f"{' '.join(parts)} Set them in .env.") from None


def origin_list(settings: Settings) -> list[str]:
    """Split the comma separated origins into a list."""
    return [origin.strip() for origin in settings.allowed_origins.split(",") if origin.strip()]


def require_secret(value: SecretStr | None, name: str) -> str:
    """Return an optional secret that the caller cannot work without.

    Args:
        value: The secret from the settings.
        name: The name of the setting, used in the error message.

    Returns:
        The secret as plain text.

    Raises:
        RuntimeError: The secret is not set.
    """
    if value is None or not value.get_secret_value():
        raise RuntimeError(f"{name} is not set. Add it to .env.")
    return value.get_secret_value()

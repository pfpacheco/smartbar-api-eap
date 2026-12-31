"""Application configuration loaded from environment variables."""

from __future__ import annotations

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings aligned with .specs/spec.yml."""

    model_config = SettingsConfigDict(
        env_prefix="SMARTBAR_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    service_name: str = "smartbar-api"
    environment: str = "development"
    log_level: str = "INFO"

    # Security & Auth
    jwt_secret_key: str = Field(
        default="dev-only-change-me-in-secret-manager-32bytes",
        min_length=16,
    )
    jwt_algorithm: str = "HS256"
    guest_session_ttl_seconds: int = 14400  # 4h
    staff_token_ttl_seconds: int = 28800  # 8h
    cors_allowed_origins: list[str] = Field(default_factory=lambda: ["http://localhost:3000"])
    chat_rate_limit_per_min: int = 20
    order_submit_rate_limit_per_min: int = 6

    # Databases & Search
    database_url: str = "mysql+pymysql://smartbar:smartbar@localhost:3306/smartbar"
    redis_url: str = "redis://localhost:6379/0"
    redis_idempotency_url: str = "redis://localhost:6379/1"
    redis_enabled: bool = False
    elasticsearch_url: str = "https://localhost:9200"
    elasticsearch_api_key: str | None = None
    elasticsearch_enabled: bool = False
    elasticsearch_menu_index: str = "menu_items_v1"
    elasticsearch_pairings_index: str = "flavor_pairings_v1"

    # Responsible Service Policy Defaults
    default_pacing_window_minutes: int = 120
    default_max_standard_drinks: float = 3.0

    # Performance & Fallback SLAs
    static_menu_fallback_timeout_ms: int = 3000
    menu_snapshot_ttl_seconds: int = 300
    menu_item_cache_ttl_seconds: int = 300
    search_cache_ttl_seconds: int = 60
    idempotency_ttl_seconds: int = 86400

    # POS Connector
    pos_webhook_url: str | None = None
    pos_standalone_kds_mode: bool = True
    pos_timeout_seconds: float = 2.0

    # LLM & LoRA
    llm_enabled: bool = False
    llm_base_url: str = "http://localhost:11434/v1"
    llm_api_key: str | None = None
    llm_model_id: str = "qwen2.5:0.5b"
    llm_lora_adapter_path: str | None = None
    llm_timeout_seconds: float = 3.0
    llm_zero_data_retention: bool = True

    # Observability
    otlp_endpoint: str | None = None
    otel_normal_sample_rate: float = 0.20


@lru_cache
def get_settings() -> Settings:
    """Return cached runtime settings instance."""
    return Settings()

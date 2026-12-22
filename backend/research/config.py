
"""Environment-based configuration. Secrets are only ever read from the
environment (or backend/.env) and are never logged or returned by the API."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[1]

SUPPORTED_SEARCH_PROVIDERS = ("tavily",)
SUPPORTED_AI_PROVIDERS = ("groq", "anthropic")

_PLACEHOLDER_MARKERS = ("your-", "your_", "changeme", "placeholder", "xxxx")


def _blank_or_placeholder(value: object) -> bool:
    if value is None:
        return True

    text = value.get_secret_value() if isinstance(value, SecretStr) else str(value)
    text = text.strip().lower()

    return text == "" or any(marker in text for marker in _PLACEHOLDER_MARKERS)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(BACKEND_DIR / ".env"),
        env_file_encoding="utf-8-sig",
        extra="ignore",
        case_sensitive=False,
    )

    # Default AI provider: GroqCloud
    ai_provider: str = "groq"

    # GroqCloud
    groq_api_key: SecretStr | None = None
    groq_model: str = "openai/gpt-oss-120b"
    groq_timeout_seconds: float = 120.0
    groq_max_retries: int = 0
    groq_max_tokens: int = 1600
    groq_temperature: float | None = None

    # Claude / Anthropic (alternative provider)
    anthropic_api_key: SecretStr | None = None
    anthropic_model: str = "claude-sonnet-5-5"
    anthropic_timeout_seconds: float = 60.0
    anthropic_max_retries: int = 2
    anthropic_max_tokens: int = 6000
    anthropic_temperature: float | None = None

    # Search
    search_provider: str = "tavily"
    search_api_key: SecretStr | None = None
    search_timeout_seconds: float = 20.0
    search_results_per_query: int = 6
    search_depth: str = "basic"

    # Server
    backend_host: str = "127.0.0.1"
    backend_port: int = 8000
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    log_level: str = "INFO"
    trust_proxy_headers: bool = False

    # Research limits
    max_search_queries: int = 3
    max_sources_to_fetch: int = 8
    max_sources_per_domain: int = 2
    min_priority_results: int = 3
    fetch_timeout_seconds: float = 15.0
    fetch_max_bytes: int = 2_000_000
    fetch_concurrency: int = 5
    fetch_max_redirects: int = 3
    fetch_allow_private_hosts: bool = False
    max_passages_per_source: int = 6
    max_chars_per_source: int = 6000
    max_evidence_chars: int = 20_000
    research_timeout_seconds: float = 120.0
    outdated_after_years: int = 3

    # Request limits
    max_request_bytes: int = 65_536
    rate_limit_requests: int = 10
    rate_limit_window_seconds: int = 60
    max_concurrent_research: int = 4
    conversation_ttl_seconds: int = 6 * 3600
    max_stored_conversations: int = 500
    max_history_turns: int = 10

    @model_validator(mode="before")
    @classmethod
    def groq_defaults(cls, values):
        # Preserve any explicit settings, including existing backend/.env values.
        if isinstance(values, dict) and str(values.get("ai_provider", "groq")).strip().lower() == "groq":
            values = dict(values)
            values.setdefault("max_sources_to_fetch", 4)
            values.setdefault("max_search_queries", 2)
            values.setdefault("max_evidence_chars", 5000)
        return values

    @field_validator(
        "groq_api_key",
        "anthropic_api_key",
        "search_api_key",
        mode="before",
    )
    @classmethod
    def _clean_secret(cls, value: object) -> object:
        return None if _blank_or_placeholder(value) else value

    @field_validator(
        "groq_model",
        "anthropic_model",
        "ai_provider",
        "search_provider",
        "search_depth",
        mode="before",
    )
    @classmethod
    def _clean_str(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value

    @field_validator("ai_provider", "search_provider", mode="after")
    @classmethod
    def _normalize_providers(cls, value: str) -> str:
        return value.lower()

    @field_validator(
        "groq_temperature",
        "anthropic_temperature",
        mode="before",
    )
    @classmethod
    def _blank_temperature(cls, value: object) -> object:
        return (
            None
            if value is None or (isinstance(value, str) and not value.strip())
            else value
        )

    # ---- Secret helpers ----

    def groq_key(self) -> str | None:
        return (
            self.groq_api_key.get_secret_value().strip()
            if self.groq_api_key
            else None
        )

    def anthropic_key(self) -> str | None:
        return (
            self.anthropic_api_key.get_secret_value().strip()
            if self.anthropic_api_key
            else None
        )

    def search_key(self) -> str | None:
        return (
            self.search_api_key.get_secret_value().strip()
            if self.search_api_key
            else None
        )

    @property
    def cors_origin_list(self) -> list[str]:
        return [
            origin.strip()
            for origin in self.cors_origins.split(",")
            if origin.strip()
        ]

    def secret_values(self) -> list[str]:
        return [
            value
            for value in (
                self.groq_key(),
                self.anthropic_key(),
                self.search_key(),
            )
            if value
        ]

    # ---- Configuration validation ----

    def missing_env_vars(self) -> list[str]:
        missing = []

        if self.ai_provider == "groq":
            if not self.groq_key():
                missing.append("GROQ_API_KEY")
            if not self.groq_model:
                missing.append("GROQ_MODEL")

        elif self.ai_provider == "anthropic":
            if not self.anthropic_key():
                missing.append("ANTHROPIC_API_KEY")
            if not self.anthropic_model:
                missing.append("ANTHROPIC_MODEL")

        if not self.search_key():
            missing.append("SEARCH_API_KEY")

        return missing

    def config_problems(self) -> list[str]:
        problems = [
            f"{name} is not set"
            for name in self.missing_env_vars()
        ]

        if self.ai_provider not in SUPPORTED_AI_PROVIDERS:
            problems.append(
                f"AI_PROVIDER '{self.ai_provider}' is not supported "
                f"(supported: {', '.join(SUPPORTED_AI_PROVIDERS)})"
            )

        if self.search_provider not in SUPPORTED_SEARCH_PROVIDERS:
            problems.append(
                f"SEARCH_PROVIDER '{self.search_provider}' is not supported "
                f"(supported: {', '.join(SUPPORTED_SEARCH_PROVIDERS)})"
            )

        return problems


@lru_cache
def get_settings() -> Settings:
    return Settings()

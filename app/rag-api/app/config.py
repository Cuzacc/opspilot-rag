"""Runtime configuration, loaded from environment variables (12-factor style)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from app import __version__

DEFAULT_KB_DIR = Path(__file__).resolve().parent.parent / "knowledge_base"


def _env_str(name: str, default: str) -> str:
    value = os.getenv(name)
    return default if value is None else value.strip()


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name, "").strip()
    try:
        return float(raw) if raw else default
    except ValueError:
        return default


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    try:
        return int(raw) if raw else default
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    app_version: str = __version__
    environment: str = "local"
    log_level: str = "INFO"
    kb_dir: Path = DEFAULT_KB_DIR

    # Redis response cache. Empty URL disables caching (outcome="bypass").
    redis_url: str = ""
    cache_ttl_seconds: int = 300
    redis_timeout_seconds: float = 0.25
    # After a Redis failure, skip Redis for this long (simple circuit breaker).
    redis_retry_after_seconds: float = 30.0

    # Gemini. Empty key => deterministic extractive answer (mode="local-fallback").
    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash"
    gemini_base_url: str = "https://generativelanguage.googleapis.com/v1beta"
    # Reasoning models think before they answer, so allow time for it.
    gemini_timeout_seconds: float = 30.0
    # Thinking tokens count against this limit; a small value can leave the answer empty.
    gemini_max_output_tokens: int = 8192

    max_top_k: int = 8

    @property
    def gemini_enabled(self) -> bool:
        return bool(self.gemini_api_key)

    @classmethod
    def from_env(cls) -> Settings:
        return cls(
            app_version=_env_str("APP_VERSION", __version__),
            environment=_env_str("APP_ENV", "local"),
            log_level=_env_str("LOG_LEVEL", "INFO").upper(),
            kb_dir=Path(_env_str("KB_DIR", str(DEFAULT_KB_DIR))),
            redis_url=_env_str("REDIS_URL", ""),
            cache_ttl_seconds=_env_int("CACHE_TTL_SECONDS", 300),
            redis_timeout_seconds=_env_float("REDIS_TIMEOUT_SECONDS", 0.25),
            redis_retry_after_seconds=_env_float("REDIS_RETRY_AFTER_SECONDS", 30.0),
            gemini_api_key=_env_str("GEMINI_API_KEY", ""),
            gemini_model=_env_str("GEMINI_MODEL", "gemini-2.5-flash"),
            gemini_base_url=_env_str(
                "GEMINI_BASE_URL", "https://generativelanguage.googleapis.com/v1beta"
            ).rstrip("/"),
            gemini_timeout_seconds=_env_float("GEMINI_TIMEOUT_SECONDS", 30.0),
            gemini_max_output_tokens=_env_int("GEMINI_MAX_OUTPUT_TOKENS", 8192),
        )

"""
backend/app/core/config.py

Loads and validates all environment configuration for the app. Nothing here talks
to the network or the DB — it's pure config so it can be imported anywhere without
side effects.
"""

from functools import lru_cache
from pathlib import Path
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

_BACKEND_DIR = Path(__file__).resolve().parents[2]
_ENV_FILE = _BACKEND_DIR / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(_ENV_FILE, ".env"),
        extra="ignore",
    )

    # --- AI engine ---
    gemini_api_key: str
    gemini_model_name: str = "gemini-3.5-flash-lite"
    gemini_rpm_limit: int = Field(default=60, description="Used by Agent 5 Mode A truncation budget")  # noqa: F821  (Field imported below)

    # --- Search / ingestion providers ---
    tavily_api_key: str | None = None
    youtube_max_concurrent_requests: int = 3          # YouTube Circuit Breaker (Step 4.3)
    duckduckgo_semaphore_limit: int = 1                # Tiered search fallback cap (Step 4.3)

    # --- Safety / verification tunables ---
    ssrf_blocked_cidrs: list[str] = ["169.254.0.0/16", "127.0.0.0/8"]
    math_verifier_timeout_sec: int = 5                 # Sandboxed subprocess kill switch
    ahdp_decoy_ratio: float = 0.30                      # 70/30 real vs decoy hints (Step 4.7)
    quiz_pass_threshold_percent: float = 80.0
    max_injection_depth: int = 2                        # Bounded remediation cap (Step 4.8)

    # --- Frontend / CORS ---
    frontend_origin: str = "http://localhost:3000"


@lru_cache
def get_settings() -> Settings:
    """FastAPI dependency-injectable singleton. Cached so .env is parsed once."""
    return Settings()  # type: ignore[call-arg]

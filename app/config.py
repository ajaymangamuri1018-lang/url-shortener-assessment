from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _read_int(name: str, default: int, *, minimum: int, maximum: int) -> int:
    raw = os.getenv(name)
    value = default if raw is None else int(raw)
    if not minimum <= value <= maximum:
        raise ValueError(f"{name} must be between {minimum} and {maximum}")
    return value


@dataclass(frozen=True, slots=True)
class Config:
    host: str = "127.0.0.1"
    port: int = 8080
    base_url: str = "http://127.0.0.1:8080"
    db_path: Path = Path("data/url_shortener.db")
    app_env: str = "development"
    management_api_key: str = ""
    max_body_bytes: int = 8_192
    rate_limit_requests: int = 60
    rate_limit_window_seconds: int = 60

    @classmethod
    def from_env(cls) -> "Config":
        config = cls(
            host=os.getenv("APP_HOST", "127.0.0.1"),
            port=_read_int("APP_PORT", 8080, minimum=1, maximum=65_535),
            base_url=os.getenv("BASE_URL", "http://127.0.0.1:8080").rstrip("/"),
            db_path=Path(os.getenv("DATABASE_PATH", "data/url_shortener.db")),
            app_env=os.getenv("APP_ENV", "development").lower(),
            management_api_key=os.getenv("MANAGEMENT_API_KEY", ""),
            max_body_bytes=_read_int(
                "MAX_BODY_BYTES", 8_192, minimum=1_024, maximum=1_048_576
            ),
            rate_limit_requests=_read_int(
                "RATE_LIMIT_REQUESTS", 60, minimum=1, maximum=100_000
            ),
            rate_limit_window_seconds=_read_int(
                "RATE_LIMIT_WINDOW_SECONDS", 60, minimum=1, maximum=3_600
            ),
        )
        config.validate()
        return config

    def validate(self) -> None:
        if self.app_env == "production" and len(self.management_api_key) < 16:
            raise ValueError(
                "MANAGEMENT_API_KEY must contain at least 16 characters in production"
            )
        if not self.base_url.startswith(("http://", "https://")):
            raise ValueError("BASE_URL must start with http:// or https://")


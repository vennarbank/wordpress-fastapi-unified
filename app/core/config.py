from __future__ import annotations

import os
import secrets
from functools import lru_cache


class Settings:
    """Central runtime configuration for the unified WordPress-parity service."""

    def __init__(self) -> None:
        self.database_url: str = os.environ.get(
            "DATABASE_URL",
            "sqlite+pysqlite:///./wp_unified.db",
        )
        # Fail closed in production; generate an ephemeral secret only when running tests/dev locally.
        secret = os.environ.get("JWT_SECRET") or os.environ.get("WP_AUTH_SECRET")
        if not secret:
            if os.environ.get("WP_ENV", "dev").lower() in ("prod", "production"):
                raise RuntimeError("JWT_SECRET or WP_AUTH_SECRET must be set in production.")
            secret = secrets.token_urlsafe(32)
        self.auth_secret: str = secret
        self.jwt_algorithm: str = os.environ.get("JWT_ALGORITHM", "HS256")
        self.jwt_ttl_seconds: int = int(os.environ.get("JWT_TTL_SECONDS", "1800"))
        self.wp_nonce_life_seconds: int = int(os.environ.get("WP_NONCE_LIFE_SECONDS", "86400"))
        self.wp_cookie_name: str = os.environ.get("WP_COOKIE_NAME", "wordpress_logged_in_unified")
        self.wp_cookie_secure: bool = os.environ.get("WP_COOKIE_SECURE", "false").lower() == "true"
        self.wp_home_url: str = os.environ.get("WP_HOME_URL", "http://localhost:8000").rstrip("/")
        self.wp_site_name: str = os.environ.get("WP_SITE_NAME", "WordPress FastAPI Unified")
        self.port: int = int(os.environ.get("PORT", "8000"))


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()

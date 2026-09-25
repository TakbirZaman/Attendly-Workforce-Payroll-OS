"""Centralized application configuration via pydantic-settings.

All environment variables are validated at startup. Secrets never appear in logs.
"""

from __future__ import annotations

import json
from functools import lru_cache
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # ── App ───────────────────────────────────────────────────
    APP_ENV: Literal["development", "staging", "production", "test"] = "development"
    APP_NAME: str = "Attendly HRMS"
    API_V1_PREFIX: str = "/api/v1"
    SECRET_KEY: str = Field(default="dev-only-change-me-in-production-32chars!!", min_length=16)
    JWT_ALGORITHM: str = "HS256"
    JWT_ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    JWT_REFRESH_TOKEN_EXPIRE_DAYS: int = 7

    # ── Database ──────────────────────────────────────────────
    DATABASE_URL: str = "postgresql+psycopg://postgres:admin123@localhost:5432/attendly"
    DB_POOL_SIZE: int = 20
    DB_MAX_OVERFLOW: int = 10
    DB_ECHO: bool = False

    # ── Redis / Celery ────────────────────────────────────────
    REDIS_URL: str = "redis://localhost:6379/0"
    CELERY_BROKER_URL: str = "redis://localhost:6379/1"
    CELERY_RESULT_BACKEND: str = "redis://localhost:6379/2"

    # ── CORS ──────────────────────────────────────────────────
    CORS_ORIGINS: str = "http://localhost:3000,http://localhost:8000"
    CORS_ALLOW_CREDENTIALS: bool = True

    @property
    def cors_origins_list(self) -> list[str]:
        return [o.strip() for o in self.CORS_ORIGINS.split(",") if o.strip()]

    # ── Rate limiting ─────────────────────────────────────────
    RATE_LIMIT_ENABLED: bool = True
    RATE_LIMIT_REQUESTS_PER_MINUTE: int = 60

    # ── Logging / observability ───────────────────────────────
    LOG_LEVEL: str = "INFO"
    LOG_JSON: bool = False
    SENTRY_DSN: str = ""
    OTEL_ENABLED: bool = False
    OTEL_EXPORTER_OTLP_ENDPOINT: str = ""

    # ── Storage ───────────────────────────────────────────────
    STORAGE_BACKEND: Literal["local", "s3"] = "local"
    S3_BUCKET: str = "attendly-dev"
    S3_REGION: str = "ap-south-1"
    AWS_ACCESS_KEY_ID: str = ""
    AWS_SECRET_ACCESS_KEY: str = ""
    S3_SIGNED_URL_EXPIRE_SECONDS: int = 3600

    # ── Tenancy ───────────────────────────────────────────────
    TENANT_RESOLVER: Literal["subdomain", "header", "jwt"] = "header"
    TENANT_HEADER: str = "X-Tenant-Domain"
    DEFAULT_TENANT_SLUG: str = "demo"

    # ── Billing ───────────────────────────────────────────────
    STRIPE_SECRET_KEY: str = ""
    STRIPE_WEBHOOK_SECRET: str = ""
    STRIPE_PRICE_IDS_JSON: str = "{}"

    @field_validator("STRIPE_PRICE_IDS_JSON")
    @classmethod
    def validate_stripe_json(cls, v: str) -> str:
        if v and v != "{}":
            try:
                json.loads(v)
            except json.JSONDecodeError as e:
                raise ValueError(f"STRIPE_PRICE_IDS_JSON must be valid JSON: {e}")
        return v

    @property
    def stripe_price_ids(self) -> dict:
        try:
            return json.loads(self.STRIPE_PRICE_IDS_JSON) if self.STRIPE_PRICE_IDS_JSON else {}
        except Exception:
            return {}

    # ── Feature flags ─────────────────────────────────────────
    ENABLE_PAYROLL: bool = True
    ENABLE_OVERTIME: bool = True
    ENABLE_ANALYTICS: bool = True

    # ── Helpers ───────────────────────────────────────────────
    @property
    def is_production(self) -> bool:
        return self.APP_ENV == "production"

    @property
    def is_development(self) -> bool:
        return self.APP_ENV == "development"

    @property
    def async_database_url(self) -> str:
        url = self.DATABASE_URL
        if url.startswith("postgresql://"):
            url = url.replace("postgresql://", "postgresql+psycopg://", 1)
        return url

    @property
    def sync_database_url(self) -> str:
        url = self.DATABASE_URL
        for suffix in ("+psycopg", "+asyncpg"):
            url = url.replace(suffix, "")
        return url


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


settings = get_settings()

"""Async SQLAlchemy database layer — production-grade.

Features:
- Settings-driven URL (env override friendly)
- Async engine with connection pool tuning (pool_size, max_overflow, pre_ping)
- `Base` declarative base for all models
- `get_db_session` FastAPI dependency with proper rollback handling
- `get_engine` / `get_session_factory` lazy singletons (test-friendly)
- Helpers `get_sync_url` for Alembic/psycopg2 and `health_check` for /health
"""

from __future__ import annotations

import os
from typing import AsyncGenerator

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from app.core.config import settings


class Base(DeclarativeBase):
    pass


# ── Engine / Session factory (lazy singletons) ──────────────────────────

_engine = None
_session_factory: async_sessionmaker[AsyncSession] | None = None


def get_engine():
    global _engine
    if _engine is None:
        _engine = create_async_engine(
            settings.async_database_url,
            echo=settings.DB_ECHO,
            pool_pre_ping=True,
            pool_size=settings.DB_POOL_SIZE,
            max_overflow=settings.DB_MAX_OVERFLOW,
            pool_recycle=3600,
        )
    return _engine


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    global _session_factory
    if _session_factory is None:
        _session_factory = async_sessionmaker(
            get_engine(),
            expire_on_commit=False,
            class_=AsyncSession,
        )
    return _session_factory


# Backwards-compat alias used by tasks.py / older code
AsyncSessionLocal = get_session_factory()


async def get_db_session() -> AsyncGenerator[AsyncSession, None]:
    """FastAPI dependency — yields a session with automatic rollback on error."""
    factory = get_session_factory()
    async with factory() as session:
        try:
            yield session
            # Commit is explicit in service/router; do not auto-commit here.
        except Exception:
            await session.rollback()
            raise


def get_sync_url() -> str:
    return settings.sync_database_url


async def health_check() -> bool:
    """Lightweight DB liveness probe for /health."""
    try:
        factory = get_session_factory()
        async with factory() as session:
            await session.execute(text("SELECT 1"))
        return True
    except Exception:
        return False


async def dispose_engine() -> None:
    """Call on app shutdown to cleanly close pool."""
    global _engine, _session_factory
    if _engine is not None:
        await _engine.dispose()
        _engine = None
        _session_factory = None

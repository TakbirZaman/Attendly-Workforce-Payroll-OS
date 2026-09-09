"""Real database layer for Leave module.

Provides:
- Base declarative base (imported by all models)
- Async engine/session for FastAPI & Alembic (Postgres via psycopg3, password admin123)
- Sync fallback for scripts where async not needed
- get_db_session dependency

In test mode (FakeRepo) this is not used; but for real Postgres e2e it connects
to localhost:5432/postgres with user postgres / password admin123 (as provided).
Override via DATABASE_URL env var.
"""
import os
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession

class Base(DeclarativeBase):
    pass

DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql+psycopg://postgres:admin123@localhost:5432/postgres"
)
# Async URL must use async driver; psycopg3 async works with postgresql+psycopg and async=True
# For sqlalchemy async, we use postgresql+psycopg and create_async_engine will handle it.
# If the URL is sync-style, convert to async by ensuring driver supports async.
# psycopg3's async engine URL is still postgresql+psycopg:// but with async engine.
ASYNC_DATABASE_URL = DATABASE_URL
if ASYNC_DATABASE_URL.startswith("postgresql://"):
    ASYNC_DATABASE_URL = ASYNC_DATABASE_URL.replace("postgresql://", "postgresql+psycopg://", 1)

# Create async engine lazily to avoid import-time DB connection
_engine = None
_session_factory = None

def get_engine():
    global _engine
    if _engine is None:
        _engine = create_async_engine(ASYNC_DATABASE_URL, echo=False, pool_pre_ping=True)
    return _engine

def get_session_factory():
    global _session_factory
    if _session_factory is None:
        _session_factory = async_sessionmaker(get_engine(), expire_on_commit=False, class_=AsyncSession)
    return _session_factory

# For tasks.py / Alembic sync-style usage, expose AsyncSessionLocal as factory
AsyncSessionLocal = get_session_factory()

async def get_db_session():
    """FastAPI dependency - yields async session."""
    factory = get_session_factory()
    async with factory() as session:
        yield session

# Helper for sync scripts / alembic offline
def get_sync_url():
    # Convert async URL to sync for psycopg2
    sync_url = DATABASE_URL
    if "+psycopg" in sync_url:
        sync_url = sync_url.replace("+psycopg", "")
    if "+asyncpg" in sync_url:
        sync_url = sync_url.replace("+asyncpg", "")
    return sync_url

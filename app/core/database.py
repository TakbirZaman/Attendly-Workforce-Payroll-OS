"""Async SQLAlchemy database configuration. Credentials must come from the environment."""
import os
from dotenv import load_dotenv

load_dotenv()
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession

class Base(DeclarativeBase):
    pass

DATABASE_URL = os.getenv("DATABASE_URL")
if DATABASE_URL and DATABASE_URL.startswith("postgresql://"):
    ASYNC_DATABASE_URL = DATABASE_URL.replace("postgresql://", "postgresql+psycopg://", 1)
elif DATABASE_URL and DATABASE_URL.startswith("postgres://"):
    ASYNC_DATABASE_URL = DATABASE_URL.replace("postgres://", "postgresql+psycopg://", 1)
elif DATABASE_URL:
    ASYNC_DATABASE_URL = DATABASE_URL
else:
    ASYNC_DATABASE_URL = None

_engine = None
_session_factory = None

def get_engine():
    global _engine
    if _engine is None:
        if not ASYNC_DATABASE_URL:
            raise RuntimeError("DATABASE_URL must be set before database access.")
        _engine = create_async_engine(ASYNC_DATABASE_URL, echo=False, pool_pre_ping=True, pool_size=5, max_overflow=10)
    return _engine

def get_session_factory():
    global _session_factory
    if _session_factory is None:
        _session_factory = async_sessionmaker(get_engine(), expire_on_commit=False, class_=AsyncSession)
    return _session_factory

# Callable proxy preserves the existing async-with API without eager engine creation.
def AsyncSessionLocal():
    return get_session_factory()()

async def get_db_session():
    factory = get_session_factory()
    async with factory() as session:
        yield session

def get_sync_url():
    if not DATABASE_URL:
        raise RuntimeError("DATABASE_URL must be set before migrations.")
    return DATABASE_URL.replace("+psycopg", "").replace("+asyncpg", "")

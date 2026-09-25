"""Alembic environment — async, multi-model aware, env-driven."""

from __future__ import annotations

import asyncio
import sys
import os
from logging.config import fileConfig

from sqlalchemy import pool
from sqlalchemy.ext.asyncio import async_engine_from_config
from alembic import context

# Ensure project root is on sys.path (for `import app...`)
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.core.config import settings  # noqa: E402
from app.core.database import Base  # noqa: E402

# Import every model so Base.metadata is complete for autogenerate
import app.modules.company.models.company  # noqa: F401
import app.modules.employee.models.employee  # noqa: F401
import app.modules.leave.models.leave  # noqa: F401
# Payroll + ancillary modules (import if present — safe to miss in early migrations)
try:
    import app.modules.payroll.models.payroll  # noqa: F401
except ImportError:
    pass
try:
    import app.modules.holiday.models.holiday  # noqa: F401
except ImportError:
    pass
try:
    import app.modules.overtime.models.overtime  # noqa: F401
except ImportError:
    pass
try:
    import app.modules.loan.models.loan  # noqa: F401
except ImportError:
    pass
try:
    import app.modules.expense.models.expense  # noqa: F401
except ImportError:
    pass

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# Allow DATABASE_URL env override at runtime
db_url = os.getenv("DATABASE_URL", settings.DATABASE_URL)
config.set_main_option("sqlalchemy.url", db_url)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
        compare_server_default=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection):
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        compare_type=True,
        compare_server_default=True,
    )
    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations():
    connectable = async_engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)
    await connectable.dispose()


def run_migrations_online() -> None:
    # Windows: psycopg async requires SelectorEventLoop
    if sys.platform == "win32":
        import selectors

        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = asyncio.SelectorEventLoop(selectors.SelectSelector())
            asyncio.set_event_loop(loop)
        # If already in a loop (e.g., pytest), reuse it
        if loop.is_running():
            # Fallback: run in new thread to avoid nested loop
            import concurrent.futures

            with concurrent.futures.ThreadPoolExecutor() as pool_exec:
                pool_exec.submit(asyncio.run, run_async_migrations()).result()
            return
        try:
            loop.run_until_complete(run_async_migrations())
        finally:
            if not loop.is_closed():
                loop.close()
    else:
        asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()

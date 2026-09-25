# syntax=docker/dockerfile:1.6
FROM python:3.11-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# System deps (psycopg needs libpq; add curl for healthcheck)
RUN apt-get update && apt-get install -y --no-install-recommends \
    libpq5 curl \
    && rm -rf /var/lib/apt/lists/*

# Dependencies layer (cached)
COPY pyproject.toml requirements.txt* ./
# Prefer pyproject if present, else requirements.txt
RUN pip install --upgrade pip && \
    if [ -f pyproject.toml ]; then pip install -e ".[test]" 2>/dev/null || pip install -e .; else pip install -r requirements.txt; fi

# App layer
COPY alembic ./alembic
COPY alembic.ini ./alembic.ini
COPY app ./app
COPY tests ./tests

# Non-root user
RUN useradd -m appuser && chown -R appuser:appuser /app
USER appuser

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8000/health || exit 1

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]

.PHONY: install lint format typecheck test cov migrate upgrade downgrade run worker beat docker-up docker-down clean

PY ?= python
PIP ?= pip

install:
	$(PIP) install -e ".[dev]"
	pre-commit install || true

lint:
	ruff check .

format:
	ruff check --fix .
	black .

typecheck:
	mypy app

test:
	pytest -v

cov:
	pytest --cov=app --cov-report=term-missing

migrate:
	alembic revision --autogenerate -m "$(msg)"

upgrade:
	alembic upgrade head

downgrade:
	alembic downgrade -1

run:
	uvicorn app.main:app --reload --port 8000

worker:
	celery -A app.core.celery_app.celery_app worker --loglevel=info

beat:
	celery -A app.core.celery_app.celery_app beat --loglevel=info

docker-up:
	docker compose up --build

docker-down:
	docker compose down -v

clean:
	find . -type d -name "__pycache__" -exec rm -rf {} +
	find . -type d -name ".pytest_cache" -exec rm -rf {} +
	find . -type d -name ".ruff_cache" -exec rm -rf {} +
	rm -rf htmlcov .coverage

.PHONY: install db-up db-down migrate dev test lint fmt

install:
	python3 -m venv .venv
	.venv/bin/pip install -e '.[dev]'

db-up:
	docker compose up -d --wait db

db-down:
	docker compose down

migrate:
	.venv/bin/alembic upgrade head

dev:
	.venv/bin/uvicorn app.main:app --reload

test:
	.venv/bin/pytest

lint:
	.venv/bin/ruff check .
	.venv/bin/ruff format --check .

fmt:
	.venv/bin/ruff check --fix .
	.venv/bin/ruff format .

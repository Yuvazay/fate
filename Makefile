PY ?= python

.PHONY: install up up-test down migrate lint format typecheck test test-unit test-int cov dashboard

install:
	$(PY) -m pip install -e ".[dev,dashboard]"

up:
	docker compose up -d postgres

up-test:
	docker compose --profile test up -d postgres_test

down:
	docker compose down

migrate:
	radar db upgrade

lint:
	ruff check src tests dashboard
	black --check src tests dashboard

format:
	ruff check --fix src tests dashboard
	black src tests dashboard

typecheck:
	mypy

test:
	pytest

test-unit:
	pytest tests/unit

test-int:
	pytest tests/integration -m integration

cov:
	pytest --cov=radar --cov-report=term-missing

dashboard:
	streamlit run dashboard/app.py

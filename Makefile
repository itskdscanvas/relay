.DEFAULT_GOAL := help
.PHONY: help setup down services migrate format check format-check lint types imports test

help: ## List the available commands
	@grep -hE '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-14s %s\n", $$1, $$2}'

setdown: ## Stop everything and keep the data
	docker compose down

services: ## Start only Postgres and Redis
	docker compose up --detach --wait postgres redis

migrate: ## Apply migrations to the database in .env
	uv run --env-file .env alembic upgrade head

format: ## Fix formatting and simple lint errors
	uv run ruff format .
	uv run ruff check --fix .

check: format-check lint types imports test ## Run everything CI runs

format-check:
	uv run ruff format --check .

lint:
	uv run ruff check .

types:
	uv run mypy

imports:
	uv run lint-imports

test: services ## Run all tests against real Postgres and Redis
	uv run pytest

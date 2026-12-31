.DEFAULT_GOAL := help
.PHONY: help setup up down services migrate run format check format-check lint types imports test

help: ## List the available commands
	@grep -hE '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-14s %s\n", $$1, $$2}'

setup: ## Install Python and all dependencies
	uv sync --locked

up: ## Build and start everything in Docker, then wait until it is healthy
	docker compose up --build --detach --wait

down: ## Stop everything and keep the data
	docker compose down

services: ## Start only Postgres and Redis
	docker compose up --detach --wait postgres redis

migrate: ## Apply migrations to the database in .env
	uv run --env-file .env alembic upgrade head

run: ## Run the app on the host, using the settings in .env
	uv run --env-file .env python -m relay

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
	uv run pytest -n 4

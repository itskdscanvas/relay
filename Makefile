.DEFAULT_GOAL := help
.PHONY: help setup up down services migrate run format check format-check lint types imports test

help: ## List the available commands
	@grep -hE '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-14s %s\n", $$1, $$2}'

setup: ## Install Python and all dependencies
	uv sync --locked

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

test: ## Run all tests
	uv run pytest

SHELL := /usr/bin/env bash
.DEFAULT_GOAL := help

PYTHON ?= python3
VENV ?= .venv
API_PORT ?= 8000
WEB_PORT ?= 5173

.PHONY: help install install-py install-web dev dev-api dev-web dev-worker migrate migrate-down lint format test test-e2e metrics db-up db-down

help: ## Show available targets
	@awk 'BEGIN {FS = ":.*## "} /^[a-zA-Z0-9_-]+:.*## / {printf "  %-14s %s\n", $$1, $$2}' $(MAKEFILE_LIST)

install: install-py install-web ## Install Python (.venv) and web (node_modules) dependencies

install-py: ## Create .venv and install api + worker with dev dependencies
	@test -d "$(VENV)" || "$(PYTHON)" -m venv "$(VENV)"
	"$(VENV)/bin/pip" install --upgrade pip
	"$(VENV)/bin/pip" install -e "./api[dev]" -e "./worker[dev]"

install-web: ## Install web frontend dependencies
	npm --prefix web install

dev: ## Run web (Vite) and api (FastAPI) together
	@if [ ! -x "$(VENV)/bin/uvicorn" ]; then \
		echo "Missing $(VENV). Run 'make install' first."; \
		exit 1; \
	fi
	@if [ ! -d "web/node_modules" ]; then \
		echo "Missing web/node_modules. Run 'make install' first."; \
		exit 1; \
	fi
	@set -euo pipefail; \
	API_PID=""; \
	WEB_PID=""; \
	cleanup() { \
		for pid in "$$API_PID" "$$WEB_PID"; do \
			if [ -n "$$pid" ]; then \
				pkill -P "$$pid" 2>/dev/null || true; \
				kill "$$pid" 2>/dev/null || true; \
			fi; \
		done; \
		wait 2>/dev/null || true; \
	}; \
	trap cleanup EXIT INT TERM; \
	"$(VENV)/bin/uvicorn" musico_api.main:app --reload --host 0.0.0.0 --port "$(API_PORT)" & \
	API_PID=$$!; \
	(cd web && exec ./node_modules/.bin/vite --port "$(WEB_PORT)") & \
	WEB_PID=$$!; \
	wait "$$API_PID" "$$WEB_PID"

dev-api: ## Run only the FastAPI dev server
	"$(VENV)/bin/uvicorn" musico_api.main:app --reload --host 0.0.0.0 --port "$(API_PORT)"

dev-web: ## Run only the Vite dev server
	npm --prefix web run dev -- --port "$(WEB_PORT)"

dev-worker: ## Run the job worker (SKIP LOCKED poll + /healthz on $PORT or :10000)
	"$(VENV)/bin/python" -m musico_worker

migrate: ## Apply Alembic migrations to head (uses DATABASE_URL from env or .env)
	"$(VENV)/bin/alembic" -c api/alembic.ini upgrade head

migrate-down: ## Roll back the latest Alembic migration
	"$(VENV)/bin/alembic" -c api/alembic.ini downgrade -1

lint: ## Run ruff, eslint, prettier check, and vue-tsc
	"$(VENV)/bin/ruff" check api worker scripts
	"$(VENV)/bin/ruff" format --check api worker scripts
	npm --prefix web run lint
	npm --prefix web run format:check
	npm --prefix web run typecheck

format: ## Auto-format Python (ruff) and web (prettier) code
	"$(VENV)/bin/ruff" format api worker scripts
	npm --prefix web run format

test: ## Run Python (pytest + >=80% coverage gate) and web (vitest) test suites
	"$(VENV)/bin/pytest" --cov=musico_api --cov-report=term-missing --cov-fail-under=80 api/tests worker/tests -v
	npm --prefix web test

test-e2e: ## Run Playwright headless browser E2E test
	npm --prefix web run test:e2e

metrics: ## Print real DB usage, job latency p50/p95, and AI cost metrics
	"$(VENV)/bin/python" scripts/metrics.py

db-up: ## Start optional local Postgres via docker compose
	docker compose up -d postgres

db-down: ## Stop optional local Postgres container
	docker compose down

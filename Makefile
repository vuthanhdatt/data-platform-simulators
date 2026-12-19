# The workspace product, in a Postgres container of its own.
#
# A separate compose project and port, so the platform's local stack, its
# volumes and its replication slot are never touched.
SHELL := /bin/bash
.DEFAULT_GOAL := help

export POSTGRES_PORT ?= 55433
COMPOSE  := docker compose -p workspace -f compose/docker-compose.yml
DSN      := postgresql://postgres:postgres@localhost:$(POSTGRES_PORT)/appdb
END_DATE ?= 2026-12-19
SEED     ?= 7

.PHONY: help
help: ## Show this help
	@grep -hE '^[a-zA-Z0-9_-]+:.*?## ' $(MAKEFILE_LIST) \
		| awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-18s\033[0m %s\n", $$1, $$2}'

.PHONY: workspace-up
workspace-up: ## Start the workspace product's Postgres
	$(COMPOSE) up -d --wait postgres

.PHONY: workspace-seed
workspace-seed: workspace-up ## Generate 24 months of history and summary.json
	mkdir -p .local
	uv run --all-extras simulators-workspace backfill --dsn $(DSN) \
		--seed $(SEED) --end-date $(END_DATE) --summary .local/summary.json

.PHONY: workspace-down
workspace-down: ## Delete the workspace product's Postgres and its data
	$(COMPOSE) down -v

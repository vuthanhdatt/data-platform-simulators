# The workspace product, in the same Postgres and database as the app simulator.
#
# The instance is the one `make up` starts in data-platform-pipelines, or this
# repository's own compose stack. Table names do not overlap.
SHELL := /bin/bash
.DEFAULT_GOAL := help

APPDB_DSN ?= postgresql://postgres:postgres@localhost:55432/appdb
END_DATE ?= 2026-12-19
SEED     ?= 7

.PHONY: help
help: ## Show this help
	@grep -hE '^[a-zA-Z0-9_-]+:.*?## ' $(MAKEFILE_LIST) \
		| awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-18s\033[0m %s\n", $$1, $$2}'

.PHONY: workspace-seed
workspace-seed: ## Generate 24 months of history and summary.json
	mkdir -p .local
	uv run --all-extras simulators-workspace backfill --dsn $(APPDB_DSN) \
		--seed $(SEED) --end-date $(END_DATE) --summary .local/summary.json

.PHONY: workspace-down
workspace-down: ## Drop the workspace tables, leaving the app's own alone
	uv run --all-extras simulators-workspace drop --dsn $(APPDB_DSN)

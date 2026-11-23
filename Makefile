# bank-mcp-codemode: shortcuts for everything you do in this repo.
# Run `make` (or `make help`) to list targets. Needs: make, uv (https://docs.astral.sh/uv/).

UV     ?= uv
CLI    := $(UV) run python -m app.backend.main
HOST   ?= 127.0.0.1
PORT   ?= 8000
MODE   ?= both

.DEFAULT_GOAL := help
.PHONY: help install env data verify static run run-save web dev serve-normal serve-codemode test lint format check clean

help: ## Show this help
	@echo "Usage: make <target> [VAR=value]"
	@echo ""
	@awk 'BEGIN {FS = ":.*## "} /^[a-zA-Z_-]+:.*## / {printf "  %-15s %s\n", $$1, $$2}' $(MAKEFILE_LIST)
	@echo ""
	@echo "Variables:  MODE=normal|codemode|both (run)   HOST=127.0.0.1  PORT=8000 (web, dev)"
	@echo "Env:        EXTRA_TOOLS=200 make run    pads the catalog with 200 extra tools"

# ---- setup ----------------------------------------------------------------
install: ## Install dependencies from uv.lock
	$(UV) sync

env: ## Create .env from .env.example if it does not exist yet
	@test -f .env && echo ".env already exists" || (cp .env.example .env && echo "created .env: now add your OPENAI_API_KEY")

data: ## Regenerate the synthetic JSON data in data/ (seeded, so identical every time)
	$(CLI) generate-data

# ---- no API key needed ------------------------------------------------------
verify: ## Check the Code Mode script against the ground truth (no LLM)
	$(CLI) verify

static: ## Tool-definition token footprint, normal vs Code Mode (no LLM)
	$(CLI) static

test: ## Run the test suite (no API key needed)
	$(UV) run pytest -q

lint: ## Lint with ruff
	$(UV) run ruff check .

format: ## Format with ruff
	$(UV) run ruff format .

check: ## Lint, format check and tests (what CI would run)
	$(UV) run ruff check .
	$(UV) run ruff format --check .
	$(UV) run pytest -q

# ---- needs an API key in .env -------------------------------------------------
run: ## Run the LangChain agent and track tokens (MODE=normal|codemode|both)
	$(CLI) run --mode $(MODE)

run-save: ## Same as run, and save results/run_<timestamp>.json
	$(CLI) run --mode $(MODE) --save

# ---- the chatbot ----------------------------------------------------------------
web: ## Start the chatbot (default http://127.0.0.1:8000)
	$(CLI) web --host $(HOST) --port $(PORT)

dev: ## Start the chatbot with auto-reload for backend code changes
	$(UV) run uvicorn app.backend.api:app --reload --reload-dir app/backend --reload-dir agent --reload-dir mcp_servers --host $(HOST) --port $(PORT)

# ---- MCP servers over stdio (to plug into another MCP client) ---------------------
serve-normal: ## Run the normal MCP server over stdio
	$(CLI) serve normal

serve-codemode: ## Run the Code Mode MCP server over stdio
	$(CLI) serve codemode

# ---- housekeeping ---------------------------------------------------------------
clean: ## Remove caches and saved run results (keeps .venv and data/)
	rm -rf .pytest_cache .ruff_cache
	find . -path ./.venv -prune -o -type d -name __pycache__ -print | xargs rm -rf
	find results -type f ! -name .gitkeep -delete

SHELL := /bin/bash
RUN := set -a && . ./.env && set +a && cd backend &&
# Accepted advisories. Each needs a reason here and in PROGRESS.md, and is dropped once a fix exists.
# CVE-2026-137940 (pillow): needs ImageMath and a crafted TIFF. We use neither, and a test refuses TIFF. No fix yet.
PIP_AUDIT_ACCEPTED := --ignore-vuln CVE-2026-137940

.PHONY: help env up down services stop install migrate seed totp api worker beat web openapi lint test e2e scan load check check-monitoring test-backup test-release

help: ## List targets
	@grep -hE '^[a-z0-9-]+:.*##' $(MAKEFILE_LIST) | awk -F ':.*## ' '{printf "%-12s %s\n", $$1, $$2}'
env: ## Create .env with random local secrets
	python3 scripts/gen_env.py
up: ## Build and start everything in Docker on http://localhost:5173
	mkdir -p .local/mail && chmod 777 .local/mail && docker compose up --build -d
down: ## Stop the Docker stack and keep its data
	docker compose down
services: ## Start PostgreSQL, PgBouncer and Redis without Docker
	bash scripts/local-services.sh start
stop: ## Stop the services started by `make services`
	bash scripts/local-services.sh stop
install: ## Install backend and frontend dependencies from the lockfiles
	cd backend && uv sync --frozen
	cd frontend && npm ci
migrate: ## Apply database migrations
	$(RUN) uv run alembic upgrade head
seed: ## Create the two fictional tenants (development only)
	$(RUN) uv run python -m app.cli seed
totp: ## Show the current authenticator code of the seeded users
	@$(RUN) uv run python -c "import os, pyotp; print(pyotp.TOTP(os.environ['TI_SEED_TOTP_SECRET']).now())"
api: ## Run the API on :8000
	$(RUN) TI_MAIL_FILE_DIR=../.local/mail uv run uvicorn app.main:app --port 8000 --reload
worker: ## Run the background worker, also for the assistant and for copies
	$(RUN) TI_MAIL_FILE_DIR=../.local/mail uv run celery -A app.workers.celery_app worker -Q celery,ai,slow -c 2 -l INFO --without-gossip --without-mingle --without-heartbeat
beat: ## Run the scheduler
	$(RUN) uv run celery -A app.workers.celery_app beat -s /tmp/tradeintel-beat
web: ## Run the frontend on :5173
	cd frontend && npm run dev
openapi: ## Regenerate the API contract and the typed client
	$(RUN) uv run python ../scripts/export_openapi.py
	cd frontend && npm run api:generate
lint: ## Lint and type-check
	cd backend && uv run ruff check . && uv run ruff format --check . && uv run mypy
	cd frontend && npm run typecheck && npm run lint
test: ## Backend tests (need `make services`) and frontend unit tests
	cd backend && uv run pytest --cov=app
	cd frontend && npm test
e2e: ## Browser tests against a running, seeded stack
	set -a && . ./.env && set +a && cd frontend && E2E_MAIL_DIR=$${E2E_MAIL_DIR:-$(CURDIR)/.local/mail} npm run e2e
scan: ## Security scans that need no account
	cd backend && uv run bandit -q -r app && uv export --frozen --no-dev --no-emit-project -o /tmp/ti-req.txt >/dev/null && uv run pip-audit --disable-pip -r /tmp/ti-req.txt $(PIP_AUDIT_ACCEPTED)
	cd frontend && npm audit --omit=dev && npm audit --audit-level=high
	gitleaks git --config .gitleaks.toml --no-banner . 
load: ## Short look at the speed (docs/runbooks/load-testing.md)
	set -a && . ./.env && set +a && BASE_URL=$${BASE_URL:-http://localhost:8000} k6 run tests/load/smoke.js
test-release: ## Try releases, a failing one and going back (needs Docker, cosign and `make up` built before)
	bash scripts/test-release.sh
test-backup: ## Try backup and restore on a database of its own (needs PostgreSQL 16 and pgBackRest)
	bash scripts/test-backup.sh
check-monitoring: ## Check alerts and the monitoring configuration (needs Docker)
	docker compose --profile observability config --quiet
	docker run --rm -v $(CURDIR)/infrastructure/observability:/o:ro --entrypoint promtool prom/prometheus:v3.17.0 test rules /o/alerts.test.yml
	docker run --rm -v $(CURDIR)/infrastructure/observability:/o:ro --entrypoint amtool prom/alertmanager:v0.35.1 check-config /o/alertmanager.yml
	docker run --rm -v $(CURDIR)/infrastructure/observability:/o:ro grafana/loki:3.7.11 -config.file=/o/loki.yml -verify-config
	docker run --rm -v $(CURDIR)/infrastructure/observability:/o:ro grafana/alloy:v1.23.0 validate /o/config.alloy
check: lint test ## Everything that needs no browser

# Deterministic gates: the same commands run locally, in the factory and in CI.
# Exit code != 0  ->  the change is rejected. No LLM involved.

.PHONY: setup gates gates-all gates-backend gates-frontend gates-factory gates-security gates-secrets format dev-backend dev-frontend \
        deps backend-deps frontend-deps \
        factory-init factory-check factory-run factory-next factory-drain factory-report factory-budget labels \
        factory-dashboard factory-dashboard-serve gates-ui ui-rules ui-e2e \
        build smoke deploy-local deploy-local-down release environments factory-dora \
        factory-schedule factory-schedule-status factory-unschedule secret-scanning \
        factory-sync deps-merge protect-main db-migrate db-backup \
        config-check factory-export factory-export-verify

PORT ?= 8765
# App dev-server ports: single source is [app] in factory/factory.toml (overridable: make dev-backend BACKEND_PORT=9000)
APP_PORT = $(shell python3 -c "import tomllib; print(tomllib.load(open('factory/factory.toml','rb')).get('app', {}).get('$(1)', $(2)))")
FRONTEND_PORT ?= $(call APP_PORT,frontend_port,5173)
BACKEND_PORT ?= $(call APP_PORT,backend_port,8000)
E2E_FRONTEND_PORT ?= $(call APP_PORT,e2e_frontend_port,5273)
E2E_BACKEND_PORT ?= $(call APP_PORT,e2e_backend_port,8100)
DB_ENV = $(call APP_PORT,db_env,'')
# Minimum line coverage of the app's unit tests: [quality] in factory/factory.toml (protected).
COVERAGE_MIN = $(shell python3 -c "import tomllib; print(tomllib.load(open('factory/factory.toml','rb'))['quality']['coverage_min'])")

# Reproducible tools: uv refuses to run when uv.lock does not match pyproject.toml, and
# node_modules is reinstalled from package-lock.json whenever the lock is newer than the install.
UV_RUN = uv run --locked
NPM_DEPS = ([ node_modules/.package-lock.json -nt package-lock.json ] || npm ci)

setup:
	cd backend && uv sync --locked
	cd frontend && npm ci && npx playwright install chromium

# The gates of the app: one target per CI job, and the list in [gates] of factory/factory.toml
# (factory/tests/test_ci_config.py fails when the lists differ).
GATES = gates-backend gates-frontend gates-ui

# All the gates of the app at the same time; the output of each one is printed in one block
# when it ends, and -k runs them all even when one fails.
# The factory's own tests are not here: no issue can touch factory/ (protected path), so they
# run in CI and in `make gates-all`.
gates:
	@$(MAKE) --no-print-directory -k -j$(words $(GATES)) --output-sync=target $(GATES)

gates-all: gates gates-factory gates-security gates-secrets

# Installs run once, before the gates that need them: two gates never install at the same time.
deps: backend-deps frontend-deps

backend-deps:
	cd backend && uv sync --locked -q

frontend-deps:
	cd frontend && $(NPM_DEPS)

gates-backend: backend-deps
	cd backend && $(UV_RUN) ruff check . && $(UV_RUN) ruff check app --select S && $(UV_RUN) ruff format --check . \
		&& $(UV_RUN) mypy \
		&& $(UV_RUN) pytest -q --cov=app --cov-report=term-missing:skip-covered --cov-fail-under=$(COVERAGE_MIN)

gates-frontend: frontend-deps
	cd frontend && npm run -s lint && npm run -s typecheck && npm test --silent && npm run -s build

# UI/UX gates: design-system rules (static) + browser tests with axe and layout checks.
gates-ui: ui-rules ui-e2e

ui-rules:
	python3 scripts/ui_rules.py

# Temporary files live in the repo's .factory/ (git-ignored), never in the shared /tmp:
# tests of other projects that watch /tmp must not see them.
ui-e2e: deps
	@mkdir -p .factory && tmp=$$(mktemp -d "$(CURDIR)/.factory/e2e-XXXXXX"); \
	export E2E_TMP_DIR="$$tmp"; \
	if [ -n "$(DB_ENV)" ]; then export $(DB_ENV)="$$tmp/e2e.db"; fi; \
	cd frontend && \
	E2E_FRONTEND_PORT=$(E2E_FRONTEND_PORT) E2E_BACKEND_PORT=$(E2E_BACKEND_PORT) \
		npx playwright test; rc=$$?; rm -rf "$$tmp"; exit $$rc

gates-factory:
	cd backend && $(UV_RUN) ruff check ../factory ../scripts/ui_rules.py --exclude ../factory/tests/fakes && $(UV_RUN) pytest -q ../factory/tests

# Known vulnerabilities in the locked dependencies (needs the network). The answer changes when
# a new advisory is published, not when the code changes: so it is a CI job and part of
# `make gates-all`, never a gate of the factory (an issue could not fix it: dependency changes
# need a person).
gates-security: backend-deps
	cd backend && $(UV_RUN) pip-audit --progress-spinner off
	cd frontend && npm audit --audit-level=high

# Credentials written in the files of the repository (factory/secret_scan.py: standard library,
# no network). An issue is checked on the lines it adds, by the dispatcher; this target reads
# every tracked file, here and in the CI job `guards`.
gates-secrets:
	python3 -m factory.secret_scan

protect-main:           ## protect main; separation of duties:  make protect-main APPROVALS=1 ADMINS=true
	REQUIRED_APPROVALS=$(or $(APPROVALS),0) ENFORCE_ADMINS=$(or $(ADMINS),false) bash scripts/protect-main.sh

secret-scanning:        ## turn on GitHub secret scanning and push protection (repo setting)
	bash scripts/setup-secret-scanning.sh

# --- Build, release, deploy --------------------------------------------------
# The app as one container image (Dockerfile): API + built frontend. Needs Docker.
# CI builds and smoke-tests it on every PR (job `build`); the registry gets it after the merge
# (.github/workflows/deliver.yml), tagged with the commit.
IMAGE ?= app:local
APP_COMMIT = $(shell git rev-parse HEAD 2>/dev/null || echo unknown)

build:                  ## build the container image of the app (IMAGE=app:local)
	docker build -t $(IMAGE) --build-arg APP_COMMIT=$(APP_COMMIT) --build-arg APP_VERSION=local .

smoke:                  ## start the image and check API, frontend, commit, non-root user
	bash scripts/smoke.sh $(IMAGE) $(APP_COMMIT)

deploy-local: build     ## run the image on this machine: http://127.0.0.1:8080 (APP_PORT=...)
	bash scripts/deploy.sh local $(IMAGE)
	bash scripts/verify-deploy.sh http://127.0.0.1:$${APP_PORT:-8080} $(APP_COMMIT)

deploy-local-down:      ## stop the local deploy (its data stay in the volume app-local-data)
	docker rm -f app-local

release:                ## publish a version (a person decides):  make release VERSION=1.2.0
	bash scripts/release.sh $(VERSION)

environments:           ## create the GitHub environments staging and production (approval)
	bash scripts/setup-environments.sh

# --- Data --------------------------------------------------------------------
# The app has a database only where APP_DB_PATH names its file (backend/app/db.py). The schema
# is migrated when the app starts; these two targets are for a person at the machine.
db-migrate:             ## apply the pending migrations:  APP_DB_PATH=data/app.db make db-migrate
	cd backend && APP_DB_PATH="$(abspath $(APP_DB_PATH))" $(UV_RUN) python -m app.db migrate

db-backup:              ## consistent copy of the database:  APP_DB_PATH=data/app.db make db-backup TO=backup.db
	cd backend && APP_DB_PATH="$(abspath $(APP_DB_PATH))" $(UV_RUN) python -m app.db backup "$(abspath $(TO))"

# --- Configuration -----------------------------------------------------------
# Every environment variable the app reads is declared in backend/app/settings.py.
config-check:           ## what the app reads and what is missing:  APP_ENV=production make config-check
	cd backend && $(UV_RUN) python -m app.settings

format:
	cd backend && uv run ruff check --fix . && uv run ruff format .
	cd frontend && npm run -s format

# In development the database is data/app.db (ignored by git) unless APP_DB_PATH says otherwise.
DEV_DB = $(CURDIR)/data/app.db

dev-backend:
	cd backend && APP_DB_PATH="$${APP_DB_PATH:-$(DEV_DB)}" $(UV_RUN) uvicorn app.main:app --reload --port $(BACKEND_PORT)

dev-frontend:
	cd frontend && FRONTEND_PORT=$(FRONTEND_PORT) BACKEND_PORT=$(BACKEND_PORT) npm run dev

# --- Software factory -------------------------------------------------------
factory-init:           ## first setup of a new project:  make factory-init ARGS="--frontend-port 5174 --backend-port 8001 --protect"
	python3 -m factory init $(ARGS)

factory-check:          ## verify prerequisites (gh auth, claude, labels, config)
	python3 -m factory check

factory-budget:         ## show the worst-case cost per issue for each risk level
	python3 -m factory budget

factory-run:            ## run one issue:  make factory-run ISSUE=12
	python3 -m factory run $(ISSUE)

factory-next:           ## run the oldest issue labelled factory:ready
	python3 -m factory next

factory-drain:          ## run every factory:ready issue, oldest first, while the budget lasts
	python3 -m factory drain

factory-sync:           ## update the factory's open PRs that main has left behind (drain does it too)
	python3 -m factory sync

deps-merge:             ## merge the open Dependabot PRs one at a time (a person decides):  make deps-merge PRS="12 11"
	python3 -m factory merge-prs $(PRS)

factory-schedule:       ## start factory-drain at fixed times (cron):  make factory-schedule CRON="0 7 * * 1-5"
	bash scripts/schedule-factory.sh install "$(CRON)"

factory-schedule-status: ## show the schedule and the last lines of its log
	bash scripts/schedule-factory.sh status

factory-unschedule:     ## remove the schedule
	bash scripts/schedule-factory.sh remove

factory-report:         ## cost/time report from the local ledger
	python3 -m factory report

factory-export:         ## copy the registers outside this machine:  make factory-export TO=/shared/factory-logs
	python3 -m factory export-logs $(if $(TO),--to "$(abspath $(TO))")

factory-export-verify:  ## check that no exported copy was changed:  make factory-export-verify TO=/shared/factory-logs
	python3 -m factory export-logs --verify $(if $(TO),--to "$(abspath $(TO))")

factory-dashboard:      ## write .factory/dashboard.html (costs, runs, issue board)
	python3 -m factory dashboard

factory-dashboard-serve: ## live dashboard on http://127.0.0.1:$(PORT), refreshes itself
	python3 -m factory dashboard --serve --port $(PORT)

factory-dora:           ## delivery metrics (DORA) from GitHub:  make factory-dora DAYS=90
	python3 -m factory dora --days $(or $(DAYS),90)

labels:                 ## create/update the GitHub labels used as factory state
	bash scripts/setup-labels.sh

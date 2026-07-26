# Makefile — single command surface for the project.
# See IMPLEMENTATION_PLAN.md Task 0.3. Every target below is real —
# test-integration/test-e2e/test-chaos print their own infrastructure
# prerequisites (Postgres/Redis/Ollama/Docker) since those aren't always
# up locally, but the commands themselves are not placeholders.

.PHONY: up down logs check coverage test test-unit test-integration test-e2e test-chaos eval benchmark seed demo types

## --- Infrastructure ---------------------------------------------------------
## Task 1.6 brings up postgres + redis. Task 1.12 adds the remaining seven
## services (api, scheduler, four worker roles, flower) to the same file —
## these targets don't change, they just start managing more services.

up:
	docker compose up -d

down:
	docker compose down

logs:
	docker compose logs -f

## --- Quality gate -----------------------------------------------------------
## Ruff, mypy and pytest are all installed and wired for real as of Task 1.1-1.5
## (Phase 1's dependency install and first tests). test-integration still
## requires Postgres + Redis, which land in Task 1.6/1.12.

check:
	ruff check .
	ruff format --check .
	mypy ragcrawl
	pytest -m unit

## Coverage gates (Task 9.5): >=40% overall, >=60% on frontier/versioning/
## indexing specifically — matches .github/workflows/ci.yml's quality-gate
## job. Needs Postgres + Redis up (pytest -m "unit or integration").
coverage:
	coverage run -m pytest -m "unit or integration"
	coverage report
	coverage report --include="ragcrawl/frontier/*" --fail-under=60
	coverage report --include="ragcrawl/versioning/*" --fail-under=60
	coverage report --include="ragcrawl/indexing/*" --fail-under=60

## --- Tests (Task 9.1 adds the e2e fixture site)

test:
	pytest

test-unit:
	pytest -m unit

test-integration:
	@echo "[Requires a running Postgres + Redis — see docs/RUNBOOK.md, Task 1.6/1.12 for Compose]"
	pytest -m integration

test-e2e:
	@echo "[Requires Postgres, Redis, Ollama, and the nginx fixture site — see docs/RUNBOOK.md]"
	python -m tests.fixtures.generate_site
	docker compose -f docker-compose.yml -f docker-compose.test.yml --profile test up -d fixture-site
	pytest -m e2e

test-chaos:
	@echo "[Requires the full Compose stack with fetch-worker scaled to >=2 — see docs/RUNBOOK.md]"
	pytest -m chaos

## --- Evaluation & benchmarking (Task 2.18 / 10.1 / 10.2) -------------------

eval:
	python -m ragcrawl.cli evaluate

benchmark:
	./scripts/record-benchmark.sh

## --- Demo path (Task 11.1) --------------------------------------------------

seed:
	docker compose exec api python -m ragcrawl.cli seed

## One-command demo: brings up the full stack plus the offline fixture
## site (docker-compose.test.yml's `test` profile — the demo's crawl
## target, so it needs no internet access), bootstraps the schema, seeds
## a real crawl, and prints where to look. `seed`/`bootstrap` run inside
## the already-built `api` container, not on the host, so a fresh clone
## needs nothing beyond `cp .env.example .env` and Docker itself.
demo:
	python -m tests.fixtures.generate_site
	docker compose -f docker-compose.yml -f docker-compose.test.yml --profile test up -d --build
	@echo "Waiting for Postgres/Redis to report healthy..."
	sleep 10
	docker compose exec api python -m ragcrawl.cli bootstrap
	docker compose exec api python -m ragcrawl.cli seed
	@echo ""
	@echo "Demo ready:"
	@echo "  API:      http://127.0.0.1:8000/api/v1  (health: http://127.0.0.1:8000/health)"
	@echo "  Flower:   http://127.0.0.1:5555"
	@echo "  Frontend: cd frontend && npm install && npm run dev — then open http://localhost:5173"

## --- Frontend type generation (Task 7.8) -----------------------------------

types:
	./scripts/generate-types.sh

# Makefile — single command surface for the project.
# See IMPLEMENTATION_PLAN.md Task 0.3.
#
# Targets marked [PENDING] are intentional placeholders: the underlying
# mechanism (Docker Compose topology, CLI commands, fixture site, etc.) does
# not exist yet and lands in a later phase. Each placeholder names the task
# that will replace it with a real command — do not hand-roll a substitute
# command here before that task lands.

.PHONY: up down logs check test test-unit test-integration test-e2e eval benchmark seed demo types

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

## --- Tests (Task 9.1 adds the e2e fixture site)

test:
	pytest

test-unit:
	pytest -m unit

test-integration:
	@echo "[Requires a running Postgres + Redis — see docs/RUNBOOK.md, Task 1.6/1.12 for Compose]"
	pytest -m integration

test-e2e:
	@echo "[PENDING Task 9.1] Requires the nginx fixture site."
	@echo "Will become: pytest -m e2e"

## --- Evaluation & benchmarking (Task 2.18 / 10.1 / 10.2) -------------------

eval:
	@echo "[PENDING Task 10.1/10.2] eval/golden_set.yaml and ragcrawl/cli/evaluate.py do not exist yet."
	@echo "Will become: python -m ragcrawl.cli evaluate"

benchmark:
	@echo "[PENDING Task 2.18] ragcrawl/cli/benchmark.py does not exist yet."
	@echo "Will become: python -m ragcrawl.cli benchmark"

## --- Demo path (Task 11.1) --------------------------------------------------

seed:
	@echo "[PENDING Task 11.1] ragcrawl/cli/seed.py does not exist yet."
	@echo "Will become: python -m ragcrawl.cli seed --config config/sites.yaml"

demo:
	@echo "[PENDING Task 11.1] One-command demo path does not exist yet."
	@echo "Will become: docker compose up -d, bootstrap schema, seed, print UI URL"

## --- Frontend type generation (Task 7.8) -----------------------------------

types:
	@echo "[PENDING Task 7.8] scripts/generate-types.sh does not exist yet."
	@echo "Will become: openapi-typescript -> frontend/src/api/generated.ts"

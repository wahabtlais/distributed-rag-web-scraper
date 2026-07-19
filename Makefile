# Makefile — single command surface for the project.
# See IMPLEMENTATION_PLAN.md Task 0.3.
#
# Targets marked [PENDING] are intentional placeholders: the underlying
# mechanism (Docker Compose topology, CLI commands, fixture site, etc.) does
# not exist yet and lands in a later phase. Each placeholder names the task
# that will replace it with a real command — do not hand-roll a substitute
# command here before that task lands.

.PHONY: up down logs check test test-unit test-integration test-e2e eval benchmark seed demo types

## --- Infrastructure (Task 1.6 / 1.12) -------------------------------------

up:
	@echo "[PENDING Task 1.6/1.12] docker-compose.yml does not exist yet."
	@echo "Will become: docker compose up -d"

down:
	@echo "[PENDING Task 1.6/1.12] docker-compose.yml does not exist yet."
	@echo "Will become: docker compose down"

logs:
	@echo "[PENDING Task 1.6/1.12] docker-compose.yml does not exist yet."
	@echo "Will become: docker compose logs -f"

## --- Quality gate -----------------------------------------------------------
## Ruff is configured (Task 0.2) and runs for real. mypy and pytest are
## configured but their tools/tests are not installed/written yet in this
## repo (no venv-setup task has run; tests/ is empty) — those steps are
## placeholders until Phase 1 (dependency install) and Phase 1+ (first tests).

check:
	ruff check .
	ruff format --check .
	@echo "[PENDING dependency install, Phase 1] mypy ragcrawl"
	@echo "[PENDING first tests, Phase 1+] pytest -m \"unit or integration\""

## --- Tests (Phase 1+ writes the first tests; Task 9.1 adds the fixture site)

test:
	@echo "[PENDING Phase 1+] No tests exist yet. Will become: pytest"

test-unit:
	@echo "[PENDING Phase 1+] No unit tests exist yet. Will become: pytest -m unit"

test-integration:
	@echo "[PENDING Phase 1+, Task 1.6] Requires a running Postgres + Redis."
	@echo "Will become: pytest -m integration"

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

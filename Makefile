.PHONY: check-fast bootstrap format lint type test acceptance architecture hygiene audit security integrity verify approvals mutation workflow-validate workflow-preflight run evaluate db-up db-down db-reset

bootstrap:
	uv sync --locked --all-groups
	git config --local core.hooksPath .githooks

check-fast:
	uv run --locked --no-sync ruff format --check src tests scripts
	uv run --locked --no-sync ruff check src tests scripts
	uv run --locked --no-sync mypy src tests scripts
	uv run --locked --no-sync pytest -m "not acceptance"

format:
	uv run --locked --no-sync ruff format src tests scripts

lint:
	uv run --locked --no-sync ruff format --check .
	uv run --locked --no-sync ruff check .

type:
	uv run --locked --no-sync mypy src tests scripts

test:
	uv run --locked --no-sync pytest -m "not acceptance" --cov --cov-report=term-missing

acceptance:
	uv run --locked --no-sync pytest -m acceptance

architecture:
	uv run --locked --no-sync lint-imports --no-cache

hygiene:
	uv run --locked --no-sync deptry .
	uv run --locked --no-sync vulture
	uv run --locked --no-sync python scripts/check_secrets.py

audit:
	uv run --locked --no-sync pip-audit --skip-editable

security:
	python3 scripts/check_secrets.py
	uv run --locked --no-sync pip-audit --skip-editable

integrity:
	uv lock --check
	python3 scripts/check_secrets.py

verify: lint type test acceptance architecture hygiene

approvals:
	uv run --locked --no-sync python scripts/check_approvals.py

mutation:
	uv run --locked --no-sync mutmut run
	uv run --locked --no-sync python scripts/check_mutation_results.py

run:
	uv run --locked --no-sync python -m sql_agent

evaluate:
	uv run --locked --no-sync python -m sql_agent.evaluation

db-up:
	docker compose up -d --wait

db-down:
	docker compose down

db-reset:
	docker compose down -v
	docker compose up -d --wait

.PHONY: check-fast ci evaluate-fast bootstrap format lint type test acceptance architecture hygiene audit security review-diff pre-commit integrity verify run evaluate publish-evaluate db-up db-down db-reset

EVAL_ARTIFACT_DIR ?= artifacts
EVAL_ARGS ?=

bootstrap:
	uv sync --locked --all-groups
	git config --local core.hooksPath .githooks

check-fast:
	uv run --locked --no-sync ruff format --check src tests scripts
	uv run --locked --no-sync ruff check src tests scripts
	uv run --locked --no-sync mypy src tests scripts
	uv run --locked --no-sync pytest -m "not acceptance"

ci: check-fast integrity

evaluate-fast:
	mkdir -p "$(EVAL_ARTIFACT_DIR)"
	uv run --locked --no-sync pytest -m "not acceptance" tests/test_validation.py tests/test_agent.py tests/test_evaluation.py tests/test_formatting.py tests/test_llm.py tests/test_telemetry.py --junitxml="$(EVAL_ARTIFACT_DIR)/evaluation-fast.xml"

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

review-diff:
	python3 scripts/review_diff.py --base "$${BASE_REF:-HEAD~1}" --head "$${HEAD_REF:-HEAD}"

pre-commit:
	python3 scripts/pre_commit.py

integrity:
	uv lock --check
	python3 scripts/check_secrets.py

verify: lint type test acceptance architecture hygiene

run:
	uv run --locked --no-sync python -m sql_agent

evaluate:
	mkdir -p "$(EVAL_ARTIFACT_DIR)"
	uv run --locked --no-sync python -m sql_agent.evaluation --report "$${EVAL_REPORT:-$(EVAL_ARTIFACT_DIR)/evaluation-live.json}" $(EVAL_ARGS)

publish-evaluate:
	uv run --locked --no-sync python -m sql_agent.evaluation --publish-report "$${EVAL_REPORT:-$(EVAL_ARTIFACT_DIR)/evaluation-live.json}"

db-up:
	docker compose up -d --wait

db-down:
	docker compose down

db-reset:
	docker compose down -v
	docker compose up -d --wait

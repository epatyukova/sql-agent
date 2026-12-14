.PHONY: check-fast ci evaluate-fast bootstrap format lint type test acceptance architecture hygiene audit security review-diff pre-commit integrity verify run evaluate db-up db-down db-reset

EVAL_ARTIFACT_DIR ?= artifacts
HARNESS_ARTIFACT_DIR ?= artifacts/harness
PYTEST_EXTRA_ARGS ?=
EVAL_ARGS ?=

bootstrap:
	uv sync --locked --all-groups
	git config --local core.hooksPath .githooks

check-fast:
	uv run --locked --no-sync ruff format --check src tests scripts
	uv run --locked --no-sync ruff check src tests scripts
	uv run --locked --no-sync mypy src tests scripts
	uv run --locked --no-sync pytest -m "not acceptance" $(PYTEST_EXTRA_ARGS)

ci:
	mkdir -p "$(HARNESS_ARTIFACT_DIR)"
	rm -f "$(HARNESS_ARTIFACT_DIR)/ci-junit.xml"
	uv run --locked --no-sync python scripts/harness_run.py --stage ci --command "make ci" --junit-xml "$(HARNESS_ARTIFACT_DIR)/ci-junit.xml" -- $(MAKE) --no-print-directory PYTEST_EXTRA_ARGS="--junitxml=$(HARNESS_ARTIFACT_DIR)/ci-junit.xml" check-fast integrity

evaluate-fast:
	mkdir -p "$(EVAL_ARTIFACT_DIR)" "$(HARNESS_ARTIFACT_DIR)"
	rm -f "$(EVAL_ARTIFACT_DIR)/evaluation-fast.xml"
	uv run --locked --no-sync python scripts/harness_run.py --stage evaluate --command "make evaluate-fast" --junit-xml "$(EVAL_ARTIFACT_DIR)/evaluation-fast.xml" -- uv run --locked --no-sync pytest -m "not acceptance" tests/test_validation.py tests/test_agent.py tests/test_evaluation.py tests/test_formatting.py tests/test_llm.py tests/test_telemetry.py tests/test_harness_telemetry.py --junitxml="$(EVAL_ARTIFACT_DIR)/evaluation-fast.xml"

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
	mkdir -p "$(HARNESS_ARTIFACT_DIR)"
	rm -f "$(HARNESS_ARTIFACT_DIR)/review-summary.json"
	uv run --locked --no-sync python scripts/harness_run.py --stage review --command "make review-diff" --review-summary "$(HARNESS_ARTIFACT_DIR)/review-summary.json" --diff-base "$${BASE_REF:-HEAD~1}" --diff-head "$${HEAD_REF:-HEAD}" -- python3 scripts/review_diff.py --base "$${BASE_REF:-HEAD~1}" --head "$${HEAD_REF:-HEAD}" --summary-json "$(HARNESS_ARTIFACT_DIR)/review-summary.json"

pre-commit:
	uv run --locked --no-sync python scripts/pre_commit.py

integrity:
	uv lock --check
	python3 scripts/check_secrets.py

verify: lint type test acceptance architecture hygiene

run:
	uv run --locked --no-sync python -m sql_agent

evaluate:
	mkdir -p "$(EVAL_ARTIFACT_DIR)" "$(HARNESS_ARTIFACT_DIR)"
	rm -f "$${EVAL_REPORT:-$(EVAL_ARTIFACT_DIR)/evaluation-live.json}"
	uv run --locked --no-sync python scripts/harness_run.py --stage evaluate --command "make evaluate" --eval-report "$${EVAL_REPORT:-$(EVAL_ARTIFACT_DIR)/evaluation-live.json}" -- uv run --locked --no-sync python -m sql_agent.evaluation --report "$${EVAL_REPORT:-$(EVAL_ARTIFACT_DIR)/evaluation-live.json}" $(EVAL_ARGS)

db-up:
	docker compose up -d --wait

db-down:
	docker compose down

db-reset:
	docker compose down -v
	docker compose up -d --wait

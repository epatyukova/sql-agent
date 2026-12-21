.PHONY: check-fast ci evaluate-fast bootstrap format lint type test acceptance architecture hygiene audit security review-diff pre-commit integrity verify run evaluate publish-evaluate db-up db-down db-reset

EVAL_ARTIFACT_DIR ?= artifacts
HARNESS_ARTIFACT_DIR ?= artifacts/harness
PYTEST_JUNIT ?=
EVAL_ARGS ?=

bootstrap:
	uv sync --locked --all-groups
	git config --local core.hooksPath .githooks

check-fast:
	uv run --locked --no-sync ruff format --check src tests scripts
	uv run --locked --no-sync ruff check src tests scripts
	uv run --locked --no-sync mypy src tests scripts
	uv run --locked --no-sync pytest -m "not acceptance" $(if $(PYTEST_JUNIT),--junitxml="$(PYTEST_JUNIT)")

# Harness reports go to private temporary files, so concurrent runs cannot clobber each
# other and an unwritable HARNESS_ARTIFACT_DIR never prevents the checks from running.
ci:
	junit="$$(mktemp "$${TMPDIR:-/tmp}/sql-agent-ci-junit.XXXXXX")" || exit 1; \
	status=0; \
	uv run --locked --no-sync python scripts/harness_run.py --stage ci --command "make ci" --artifact-dir "$(HARNESS_ARTIFACT_DIR)" --junit-xml "$$junit" -- $(MAKE) --no-print-directory PYTEST_JUNIT="$$junit" check-fast integrity || status=$$?; \
	rm -f "$$junit"; \
	exit $$status

# The report is written to a unique file and renamed into place, so readers never see
# a partial file and concurrent runs cannot read each other's results.
evaluate-fast:
	mkdir -p "$(EVAL_ARTIFACT_DIR)"
	junit="$$(mktemp "$(EVAL_ARTIFACT_DIR)/.evaluation-fast.XXXXXX")" || exit 1; \
	status=0; \
	uv run --locked --no-sync python scripts/harness_run.py --stage evaluate --command "make evaluate-fast" --artifact-dir "$(HARNESS_ARTIFACT_DIR)" --junit-xml "$$junit" -- uv run --locked --no-sync pytest -m "not acceptance" tests/test_validation.py tests/test_agent.py tests/test_evaluation.py tests/test_formatting.py tests/test_llm.py tests/test_telemetry.py tests/test_harness_telemetry.py --junitxml="$$junit" || status=$$?; \
	if [ -s "$$junit" ]; then mv -f "$$junit" "$(EVAL_ARTIFACT_DIR)/evaluation-fast.xml"; else rm -f "$$junit"; fi; \
	exit $$status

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
	summary="$$(mktemp "$${TMPDIR:-/tmp}/sql-agent-review-summary.XXXXXX")" || exit 1; \
	status=0; \
	uv run --locked --no-sync python scripts/harness_run.py --stage review --command "make review-diff" --artifact-dir "$(HARNESS_ARTIFACT_DIR)" --review-summary "$$summary" --diff-base "$${BASE_REF:-HEAD~1}" --diff-head "$${HEAD_REF:-HEAD}" -- python3 scripts/review_diff.py --base "$${BASE_REF:-HEAD~1}" --head "$${HEAD_REF:-HEAD}" --summary-json "$$summary" || status=$$?; \
	rm -f "$$summary"; \
	exit $$status

pre-commit:
	uv run --locked --no-sync python scripts/pre_commit.py

integrity:
	uv lock --check
	python3 scripts/check_secrets.py

verify: lint type test acceptance architecture hygiene

run:
	uv run --locked --no-sync python -m sql_agent

evaluate:
	report="$${EVAL_REPORT:-$(EVAL_ARTIFACT_DIR)/evaluation-live.json}"; \
	mkdir -p "$$(dirname "$$report")" || exit 1; \
	rm -f "$$report"; \
	tmp="$$(mktemp "$$(dirname "$$report")/.evaluation-live.XXXXXX")" || exit 1; \
	status=0; \
	uv run --locked --no-sync python scripts/harness_run.py --stage evaluate --command "make evaluate" --artifact-dir "$(HARNESS_ARTIFACT_DIR)" --eval-report "$$tmp" -- uv run --locked --no-sync python -m sql_agent.evaluation --report "$$tmp" $(EVAL_ARGS) || status=$$?; \
	if [ -s "$$tmp" ]; then mv -f "$$tmp" "$$report"; else rm -f "$$tmp"; fi; \
	exit $$status

publish-evaluate:
	uv run --locked --no-sync python -m sql_agent.evaluation --publish-report "$${EVAL_REPORT:-$(EVAL_ARTIFACT_DIR)/evaluation-live.json}"

db-up:
	docker compose up -d --wait

db-down:
	docker compose down

db-reset:
	docker compose down -v
	docker compose up -d --wait

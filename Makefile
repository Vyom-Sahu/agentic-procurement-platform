SHELL := /bin/bash
.NOTPARALLEL:

.PHONY: up down prewarm-models schema-erp schema-rag migrate seed-erp gen-docs ingest seed-users seed \
	test lint type gen-api demo-smoke demo demo-live extraction-report pitch-metrics

up:
	@echo "pending: lands in todo 2"

down:
	@echo "pending: lands in todo 2"

prewarm-models:
	@echo "pending: lands in todo 3"

schema-erp:
	@echo "pending: lands in todo 5"

schema-rag:
	@echo "pending: lands in todo 13"

migrate: prewarm-models schema-erp schema-rag
	@echo "pending: lands in todo 4"

seed-erp:
	@echo "pending: lands in todo 5"

gen-docs:
	@echo "pending: lands in todo 7"

ingest: prewarm-models
	@echo "pending: lands in todo 13"

seed-users:
	@echo "pending: lands in todo 9"

seed: prewarm-models seed-erp gen-docs ingest seed-users

test:
	uv run pytest -m "not live"

lint:
	uv run ruff check .

type:
	uv run mypy src

gen-api:
	@echo "pending: lands in todo 30"

demo-smoke: prewarm-models
	@echo "pending: lands in todo 29"

demo: prewarm-models
	@echo "pending: lands in todo 34"

demo-live: prewarm-models
	@echo "pending: lands in todo 34"

extraction-report:
	@echo "pending: lands in todo 33"

pitch-metrics:
	@echo "pending: lands in todo 35"

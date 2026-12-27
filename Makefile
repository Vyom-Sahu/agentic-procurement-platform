SHELL := /bin/bash
.NOTPARALLEL:

.PHONY: up down prewarm-models schema-erp schema-rag migrate seed-erp gen-docs ingest seed-users seed \
	test lint type gen-api env-file bootstrap demo-smoke demo require-live demo-live extraction-report pitch-metrics

up:
	docker compose up -d --wait

down:
	docker compose down

# Downloads the embedding model to the host cache, then seeds the containers' cache volume from it.
prewarm-models:
	@uv run python -m procurement.embeddings.prewarm
	@docker compose run --rm --no-deps -T --user root \
		-v "$$(uv run python -c 'from procurement.config import get_settings; print(get_settings().fastembed_cache)'):/seed:ro" \
		api sh -c 'cp -a -n /seed/. /models/fastembed/ && chown -R appuser:appuser /models/fastembed'

schema-erp:
	uv run python scripts/apply_erp_schema.py

schema-rag:
	uv run python scripts/apply_rag_schema.py

migrate: prewarm-models schema-erp schema-rag
	uv run alembic upgrade head
	uv run python scripts/setup_persistence.py

seed-erp:
	uv run python scripts/seed_erp.py

gen-docs:
	uv run python scripts/generate_sample_docs.py --check

ingest: prewarm-models
	uv run python -m procurement.rag.ingest

seed-users:
	uv run python scripts/seed_users.py

seed: prewarm-models seed-erp gen-docs ingest seed-users

test:
	uv run pytest -m "not live"

lint:
	uv run ruff check .

type:
	uv run mypy src

gen-api:
	uv run python -m procurement.api.export_openapi > console/openapi.json
	cd console && npx openapi-typescript openapi.json -o src/api/schema.d.ts

env-file:
	@test -f .env || cp .env.example .env

# Everything a demo needs, in the only order that works: the databases exist before the servers.
bootstrap: env-file prewarm-models
	docker compose up -d --wait postgres supplier-portal
	$(MAKE) migrate
	$(MAKE) seed
	docker compose up -d --wait api mcp-erp-sql mcp-documents mcp-supplier

demo-smoke: export LLM_PROVIDER = fake
demo-smoke: bootstrap
	uv run python scripts/demo_smoke.py

demo: export LLM_PROVIDER = fake
demo: bootstrap
	uv run python scripts/demo.py

require-live: env-file
	@uv run python scripts/demo.py --check-live

# The same scenarios on the real model, which costs money. Never run in CI.
demo-live: export LLM_PROVIDER = anthropic
demo-live: require-live bootstrap
	uv run python scripts/demo.py

# Calls the live model, which costs money.
extraction-report:
	uv run python scripts/extraction_accuracy.py

pitch-metrics:
	uv run python scripts/render_pitch_metrics.py

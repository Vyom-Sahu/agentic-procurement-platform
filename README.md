# Agentic procurement platform

A pitch prototype of AI-assisted purchasing. A requester describes what they need and uploads
supplier quotations as PDFs. A team of specialized agents plans the work, reads the quotations and
checks their arithmetic, looks up stock and supplier history, compares prices, applies the
purchasing policy and recommends a supplier. Orders that are large or over budget wait for a human
approver. Every step is recorded.

Everything runs locally in Docker. By default the language model is simulated, so no API key is
needed. The simulation only knows the sample PDFs in `samples/quotations/`.

## Quickstart

You need Docker, [uv](https://docs.astral.sh/uv/) and `make`. The first run downloads images,
packages and a small embedding model.

```bash
git clone https://github.com/Vyom-Sahu/agentic-procurement-platform.git
cd agentic-procurement-platform
make demo
```

`make demo` sets everything up, runs five scenarios through the API and prints a summary. The stack
stays up afterwards:

- Console: <http://localhost:8000>. Sign in as `requester@local`, `approver@local`,
  `approver2@local` or `admin@local` with the demo password from `.env.example`.
- API reference: <http://localhost:8000/docs>.

`make down` stops the stack and keeps its data.

## The pitch run

`make demo-live` runs the same scenarios on Claude. It needs a paid key in `.env`:

```bash
LLM_PROVIDER=anthropic
ANTHROPIC_API_KEY=...
```

Also set `MODEL_PRICES_USD_PER_MTOK` to the current prices, otherwise costs are shown as unknown.
`make extraction-report` measures how accurately the model reads the sample PDFs, and
`make pitch-metrics` writes the measured figures into the [pitch overview](docs/pitch-overview.md).

## What is where

| Feature | Component |
| --- | --- |
| Planning, routing, parallel work | `src/procurement/orchestration` (LangGraph) |
| Specialized agents | `src/procurement/orchestration/nodes/workers` |
| Quotation upload and storage | `src/procurement/quotations`, `api/routers/quotations.py` |
| Quotation reading and arithmetic checks | `src/procurement/mcp_servers/documents` |
| Questions to the ERP in SQL | `src/procurement/mcp_servers/erp_sql` |
| Supplier portal | `src/procurement/mcp_servers/supplier_api` |
| Policy and history search | `src/procurement/rag` |
| Approval and budget rules | `src/procurement/policy` |
| Quote comparison | `src/procurement/pricing` |
| Short and long-term memory | `src/procurement/orchestration/persistence.py` |
| Retries and fallbacks | `src/procurement/reliability.py`, `src/procurement/llm` |
| Timeline, tokens, time and cost | `orchestration/events.py`, `orchestration/usage.py` |
| Login, roles, separation of duties | `src/procurement/auth`, `api/routers/approvals.py` |
| Tamper-evident audit log | `src/procurement/audit` |
| Accuracy and trajectory checks | `src/procurement/evals` |
| Web console | `console` |

Other folders: `db` holds the SQL for roles and schemas, `scripts` the setup, demo and check
scripts, `samples` the quotation PDFs, `tests` the tests.

## Tests

| Tier | Command | Needs |
| --- | --- | --- |
| Unit and integration | `make test` | Postgres from the stack, no key |
| Lint and types | `make lint`, `make type` | nothing |
| Console | `npm ci --prefix console`, then `npm test --prefix console` | Node 22 or later |
| One request end to end | `make demo-smoke` | Docker, no key |
| Five scenarios end to end | `make demo` | Docker, no key |
| Live model | `uv run pytest -m live` | a paid key |

Tests use a database of their own and leave the demo data alone.

## Documentation

- [Architecture](docs/architecture.md): diagrams, data model and decisions
- [Runbook](docs/runbook.md): operating the stack
- [Enterprise adoption](docs/enterprise-adoption.md): replacing the simulated parts
- [Pitch overview](docs/pitch-overview.md): one page for decision makers

## Dependencies

All versions are locked in `uv.lock` and `console/package-lock.json`. One combination needs an
explicit pin:

- `langchain-mcp-adapters` does not work with version 2 of the `mcp` SDK, so `mcp` is held below 2.
  FastMCP 4 requires `mcp` 2, so the lock resolves to FastMCP 3. Lift the pin when the adapters
  support `mcp` 2.

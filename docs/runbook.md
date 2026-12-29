# Runbook

All commands run in the repository root. Settings live in `.env`; `.env.example` explains each one. Run `make up`
after a change, because the containers read their settings at start.

## Start and stop

| Task | Command |
| --- | --- |
| First start, or after changes to schemas or seeds | `make bootstrap` |
| Start an existing setup | `make up` |
| Stop, keeping all data | `make down` |
| Check that it works | `make demo-smoke` |

`make bootstrap` performs these steps in the only order that works:

1. `make prewarm-models` downloads the embedding model once.
2. `docker compose up -d --wait postgres supplier-portal`
3. `make migrate` creates or upgrades all schemas.
4. `make seed` loads ERP data, documents and users. It can be repeated safely.
5. `docker compose up -d --wait api mcp-erp-sql mcp-documents mcp-supplier`

To start over with empty data, run `docker compose down -v` and then `make bootstrap`. This deletes
all requests, orders, uploaded quotations and audit records.

## Recovery

Restart the API: `docker compose restart api`. At startup it finds unfinished runs and continues
each from its last checkpoint:

- running, but driven by nobody: continues where it stopped
- pending: starts
- waiting, although the decision is already stored: receives the decision

A run waiting for an open approval needs nothing. A failed run stays failed and shows its reason;
submit a new request after fixing the cause.

| Reason | Meaning |
| --- | --- |
| `extraction:transport` | The documents server was not reachable |
| `extraction:no_quotes_extracted` | None of the PDFs could be read. The simulation reads only the sample PDFs |
| `policy_check:no_quotes` | No quotation could be compared, for example because none is in rupees |
| `router:loop_guard`, `router:plan_deadlock` | The plan did not finish within `MAX_PLAN_ITERATIONS`, or its tasks wait for each other |
| `exception:<name>` | An unexpected error; see `docker compose logs api` |

## Audit log

The audit log consists of hash chains, one for the API, one for the runs and one per MCP server.
Each record contains the hash of the previous one, so a changed or removed record breaks its chain.

- Check: `GET /admin/audit/verify` as an administrator, or the badge in the console.
- `ok: false` comes with `first_bad_seq`, the position of the first record that does not fit. Every
  record before it is intact. Keep the database as it is and investigate from that record.
- Removing the newest records leaves a shorter but valid chain. To notice that, regularly record
  each chain's `length` from the same response in a system outside this database. A length must
  never decrease.

## Costs and model prices

Set `MODEL_PRICES_USD_PER_MTOK` in `.env` to the current list prices in US dollars per million
tokens, and `USD_INR_RATE` to also see rupees. Then run `make up`. Without prices, costs are
reported as unknown. Prices apply to all runs when they are displayed, including older ones.

## Quotation files

Uploaded PDFs are in the Docker volume `quotations`, as `<request id>/<sha256>.pdf`. The API writes
them, the documents server can only read them. Deleting an attachment from a draft deletes its file.
Files of submitted requests are kept, because they are evidence for the decision. There is no
automatic cleanup: agree on a retention period and delete the folders of older
requests. Their extracted content also remains in `erp.quotation_extracts` and in the checkpoints in
the `langgraph` schema, so include both.

## Rotate secrets

- `JWT_SECRET`: change it in `.env` and run `make up`. Everybody has to sign in again.
- `MCP_ERP_TOKEN`, `MCP_DOCS_TOKEN`, `MCP_SUPPLIER_TOKEN`: change them in `.env` and run `make up`.
  Compose restarts the API and the servers with the new values.
- Database passwords are set when the database is first created. Changing them also needs
  `ALTER ROLE` in Postgres.

## Change the embedding model

This needs a code change first, because only one local model is built in. Do not drop any table
before step 3 passes.

1. For another local model, change `FASTEMBED_MODEL` in `src/procurement/embeddings/__init__.py` to a
   model that fastembed supports. For a hosted provider, implement the `VoyageEmbeddings` class or
   one like it, and let `prewarm.py` skip the download for that provider.
2. Set `EMBEDDING_DIM`, and for a hosted provider `EMBEDDINGS_PROVIDER` and its API key, in `.env`.
   Also add the key to the `api` service in `docker-compose.yml`, which passes on only the
   settings it lists.
3. Run `make prewarm-models`. It fails when `EMBEDDING_DIM` does not fit the model.
4. Stop the API with `docker compose stop api`. Vectors of different models cannot be compared,
   even at the same size, so the tables must be created again. As the schema owner, drop
   `rag.chunks`, `rag.documents`, `langgraph.store_vectors` and `langgraph.vector_migrations`.
5. Run `docker compose build`, `make migrate`, `make ingest` and `make up`.

Notes on suppliers written before the change are kept, but similarity search no longer finds them.
The newest note of each supplier is still used.

## Capacity

The API must run as one process (`--workers 1`), because it keeps the queue of runs in memory. At
most `MAX_CONCURRENT_RUNS` runs execute at once; others wait and start in turn. Two processes could
not damage a run, because a database lock protects it, but each would have a queue of its own.
Scaling out needs a shared queue first; see [enterprise adoption](enterprise-adoption.md).

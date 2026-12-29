# Enterprise adoption

The prototype simulates the systems around it. Each simulated part sits behind an interface, so it
can be replaced on its own.

## What to replace

| Part | Here | In the enterprise | Where |
| --- | --- | --- | --- |
| ERP reads | MCP server on seeded tables | The same server on a read replica, or the vendor's MCP server | `mcp_servers/erp_sql` |
| ERP writes | Draft orders in a local table | An adapter to the ERP's order API that implements `ProcurementWriter` | `orchestration/ports.py`, `adapters/erp_writer.py` |
| Supplier portal | Simulated HTTP service | The real portal or supplier network | `mcp_servers/supplier_api` |
| Identity | Local users and signed tokens | A `TokenVerifier` for OIDC that checks tokens against the provider's JWKS | `auth/protocol.py` |
| Console session | Token in sessionStorage | An httpOnly cookie set by a backend login | `console/src/api/client.ts` |
| Document storage | Docker volume | Object storage with the same path, `<request id>/<sha256>.pdf` | `quotations/storage.py` |
| Database | Postgres in Docker | Managed Postgres. Each role has a DSN setting, such as `APP_DSN`, that replaces the composed address; pass it to the containers in `docker-compose.yml`. `LANGGRAPH_DSN` must keep the option `-csearch_path=langgraph,public` | `config.py` |
| Embeddings | Small local model | The company's embedding endpoint | `embeddings` |
| Language models | Simulated, or the Anthropic API | Other model IDs through settings, or Claude on AWS Bedrock or Google Cloud Vertex AI | `llm/factory.py` |
| Secrets | `.env` file | A vault that provides environment variables | `config.py` |
| Tracing | Timeline in the database | Langfuse or OpenTelemetry, attached as another callback of the run | `orchestration/runner.py` |
| Transport | HTTP with bearer tokens inside one network | TLS everywhere, and mTLS between the API and the MCP servers | deployment |

Bedrock and Vertex AI are options to evaluate if model traffic must stay in a region. Confirm first
that the models you need are available in that region.

Keep these when replacing a part:

- The SQL guard stays in front of any database, and its role stays read-only.
- Writes to the ERP carry the run id, so that repeating them after a crash creates no second order.
- Each MCP server keeps its own credentials and its own audit chain.

## Later add-ons

Deliberately left out of the prototype:

- Request changes: an approver sends a request back for revision instead of rejecting it.
- Tracing dashboard, for example Langfuse.
- Golden-dataset evaluation: scoring of whole recommendations against expert decisions.
- Capacity rejection: refusing new runs when the queue is long. Today they wait.
- Admin endpoint for recovery. Today a restart does the same.

## Not ready for production

| Limitation | Upgrade |
| --- | --- |
| One API process with an in-memory queue | A shared job queue with separate workers. The database lock per run already prevents double execution |
| Token in sessionStorage, readable by scripts on the page | Login through the backend with an httpOnly cookie |
| Docker Compose on one machine | The company's container platform, with managed Postgres and backups |
| Quotation files on local disk | Object storage with retention rules and virus scanning |
| Demo users with a shared password | Single sign-on through OIDC |
| Audit chain lengths are not recorded elsewhere | Export them regularly to a separate system |

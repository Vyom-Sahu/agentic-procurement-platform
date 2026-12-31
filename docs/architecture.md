# Architecture

## System context

```mermaid
flowchart LR
    requester([Requester]) --> platform[Procurement platform]
    approver([Approver]) --> platform
    admin([Administrator]) --> platform
    platform -->|PDFs and prompts, live mode only| claude[Claude API]
    platform -->|simulated here| erp[(ERP)]
    platform -->|simulated here| portal[Supplier portal]
```

## Containers

Only the API, Postgres and the supplier portal are published to the host. The MCP servers are
reachable only inside the Compose network and require a bearer token each.

```mermaid
flowchart TB
    browser[Browser] --> api
    subgraph compose[Docker Compose]
        api[api: FastAPI, console, run engine]
        docs[mcp-documents]
        sql[mcp-erp-sql]
        supplier[mcp-supplier]
        portal[supplier-portal]
        pg[(postgres with pgvector)]
        volume[/quotations volume/]
        api -->|MCP| docs
        api -->|MCP| sql
        api -->|MCP| supplier
        supplier --> portal
        api --> pg
        docs --> pg
        sql -->|read-only role| pg
        supplier -->|audit only| pg
        api -->|read and write| volume
        docs -->|read-only| volume
    end
    api -.->|live mode| claude[Claude API]
    docs -.->|live mode| claude
```

The API runs as a single process, because the queue of waiting runs lives in its memory.

## Agent graph

The planner decides which workers a request needs. The router starts every task whose dependencies
are done, so independent tasks run in parallel, and returns to the planner's list until it is
finished. With the usual plan the waves are: extraction and inventory, then supplier_intel, then
pricing.

```mermaid
flowchart TD
    begin([start]) --> intake --> planner --> router
    router -->|ready tasks| extraction --> router
    router -->|ready tasks| inventory --> router
    router -->|ready tasks| supplier_intel --> router
    router -->|ready tasks| pricing --> router
    router -->|all done| policy_check --> recommend --> approval_gate
    approval_gate -->|decision, or none needed| finalize --> done([end])
    router -->|no quotes, loop, deadlock| error_handler
    policy_check -->|nothing to compare| error_handler
    recommend -->|nothing to compare| error_handler
    error_handler --> done
```

- Language models plan, summarize, write SQL and argue. Code validates the plan, compares prices,
  applies the approval and budget rules and writes the order.
- `approval_gate` stops the graph with an interrupt. The run continues from its checkpoint when the
  decision arrives, even after a restart.
- `finalize` is the only node with side effects. Each write is keyed by the run, so repeating it
  changes nothing.

## From upload to order

```mermaid
sequenceDiagram
    actor R as Requester
    actor A as Approver
    participant API
    participant Run as Run engine
    participant G as Agent graph
    R->>API: create draft
    R->>API: upload quotation PDFs
    API->>API: check type, size, pages, duplicates
    R->>API: submit
    API->>Run: start run
    API-->>R: 202 with run id
    Run->>G: execute under a lock
    G-->>Run: interrupt with approval request
    Run->>API: run awaits approval
    A->>API: open approval, decide
    API->>API: refuse own requests and second decisions
    API->>Run: resume run
    API-->>A: 202
    Run->>G: continue from checkpoint
    G->>G: draft order, record decision, remember outcome
    R->>API: read timeline and usage
```

## Data flow

```mermaid
flowchart LR
    pdf[Quotation PDFs] --> extraction[Extraction and arithmetic checks]
    extraction --> compare[Price comparison]
    erp[(ERP tables)] -->|MCP, guarded SQL| compare
    portal[Supplier portal] -->|MCP| compare
    history[(Purchase history)] -->|search| compare
    memory[(Notes on suppliers)] -->|search| compare
    compare --> rules[Policy and budget rules]
    policies[(Policy documents)] -->|search| rules
    rules --> decision[Recommendation and decision]
    decision --> order[(Purchase order)]
    decision -->|outcome| memory
    extraction --> audit[(Audit chains)]
    compare --> audit
    decision --> audit
```

PDF content is untrusted. The model that reads it has no tools, its output must fit a fixed schema,
and texts from documents, tools and memory are framed as data in later prompts.

## Data model

One Postgres database with four schemas and one role per purpose:

| Schema | Tables | Written by |
| --- | --- | --- |
| `app` | `users`, `purchase_requests`, `quotation_documents`, `runs`, `run_events`, `approvals`, `procurement_decisions`, `audit_log` | API and runner; `audit_log` only by its own role, which cannot change or delete rows |
| `erp` | `suppliers`, `supplier_performance`, `products`, `inventory`, `purchase_orders`, `quotation_records`, `quotation_extracts` | seed scripts; draft orders by `finalize`; extracts by the documents server |
| `rag` | `documents`, `chunks` | `make ingest` |
| `langgraph` | checkpoints, store | LangGraph |

```mermaid
erDiagram
    users ||--o{ purchase_requests : creates
    purchase_requests ||--o{ quotation_documents : has
    purchase_requests ||--o{ runs : "is processed by"
    runs ||--o{ run_events : records
    runs ||--o| approvals : "waits for"
    runs ||--o| procurement_decisions : "ends in"
    procurement_decisions ||--o{ purchase_orders : drafts
    suppliers ||--o{ quotation_documents : "is quoted in"
    suppliers ||--o{ purchase_orders : receives
```

## Decisions

| Decision | Reason |
| --- | --- |
| LangGraph with our own supervisor | Checkpoints, interrupts and parallel steps are built in, and the routing stays readable |
| Tools through MCP servers | Each server holds only its own credentials, and a real system can replace one without touching the agents |
| Claude reads the PDFs directly | No separate parsing stack to run |
| SQL guard, read-only role and schema card | Three independent barriers around SQL written by a model |
| Rules in code, not in prompts | Approval, budget and arithmetic must not depend on a model's mood |
| Postgres for everything | One system to operate, including search and checkpoints |
| Simulated systems behind interfaces | The prototype can be checked locally now and connected later |

Revision of 2026-12-27:

- Quotations are uploaded with each request instead of being registered in the ERP beforehand.
- Nobody decides their own request, whatever their role.
- Exceeding the budget requires approval, whatever the amount.
- A quotation whose printed numbers do not add up requires approval, whatever the amount
  (added 2026-12-31).
- Amounts are in Indian rupees. Approval is required from INR 5,00,000.
- Decisions are approve or reject. Asking for changes, a tracing dashboard, a golden-dataset
  evaluation and a manual recovery endpoint were left out; see the
  [later add-ons](enterprise-adoption.md#later-add-ons).
- Tokens, time and cost are measured for every run.

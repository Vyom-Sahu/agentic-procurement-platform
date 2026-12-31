# AI-assisted purchasing on one page

## The problem

Comparing supplier quotations is slow manual work. Somebody retypes figures from PDFs, checks sums,
looks up past deliveries and searches the policy for the right approver. Mistakes surface late, and
the reasons for a choice are rarely written down.

## The flow

1. The requester enters product, quantity, budget and date, and uploads the quotations.
2. Agents read the PDFs and check the arithmetic, while others look up stock, delivery records and
   earlier decisions.
3. Code ranks the offers by price, delivery time and supplier performance, with offers inside the
   budget first.
4. Code applies the policy. Orders from INR 5,00,000, orders over budget and quotations whose numbers
   do not add up need an approver.
5. The approver sees the comparison, the reasoning, missing data and warnings, and decides. Nobody
   can approve their own request.
6. The platform drafts the purchase order, remembers the outcome and keeps a tamper-evident record.

When a source is down, the run continues where it safely can, and the approver sees what is missing.

## What leaves your network

| Data | Where it goes |
| --- | --- |
| Quotation PDFs and prompts | The model provider, in live mode |
| Embeddings, database, files, audit log | They stay local |

Prompts contain what the agents need: request details, quoted prices, stock levels, supplier records,
earlier outcomes with approver comments, and policy excerpts.

To keep model traffic in a region, evaluate Claude on AWS Bedrock or Google Cloud Vertex AI.

## Measured results

<!-- metrics:start -->
Not yet measured: run `make demo-live` and `make extraction-report` (paid API key required)
<!-- metrics:end -->

## Connecting your ERP

The ERP, the supplier portal, identity, storage and models sit behind interfaces and can be replaced
one at a time. The [adoption guide](enterprise-adoption.md) lists each one with its replacement.

## What is still simulated

The ERP and its data, the supplier portal, the sample quotations and the users. The language model is
real in live mode and simulated in the free demo.

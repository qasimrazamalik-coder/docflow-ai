# From MVP to a Production Tool for Business Clients

The MVP proves the full flow. Below is what a production version needs, grouped by phase, with effort estimates for one senior engineer. Estimates are planning figures, not commitments.

## Phase 1: Production foundations (2-3 weeks)

| Item | Detail |
|---|---|
| Real identity and multi-tenancy | Supabase Auth, Clerk or Auth0; organisations, roles (owner, editor, viewer), invitations; tenant ID on every row; Postgres row-level security. |
| Postgres + pgvector | Move storage to Postgres (`DOCFLOW_DATABASE_URL` is already supported; add `psycopg[binary]`). Store embeddings in a `vector` column with an HNSW index. |
| Object storage | Original files in S3, Cloudflare R2 or Supabase Storage with signed URLs, encryption at rest, and retention rules. |
| Job queue | The workflow is resumable with a lease per job (`jobs.state`, `jobs.lease_until`). A queue (Celery, Arq or a Postgres queue such as pgmq) would add retries and concurrency limits without the browser driving it. |
| Shared cache and rate limiting | Done in Postgres. Redis only if request volume makes the extra writes a bottleneck. |
| Observability | Structured logs, OpenTelemetry traces per job step, Sentry for errors, and LLM tracing with Langfuse. |

## Phase 2: Better AI quality (2-3 weeks)

| Item | Detail |
|---|---|
| Neural embeddings and reranking | `bge-small`/`e5` embeddings plus a cross-encoder reranker on the top 20 hits. |
| OCR | Done with a hosted vision model. Add Tesseract or a local model for offline OCR and very large scans. |
| Document-type templates | Field schemas per type (invoice, contract, purchase order, bank statement), each with its own report layout. |
| Evaluation suite | A labelled set of 50-100 client-like documents; measure field accuracy, citation faithfulness and answer correctness (for example with DeepEval or Ragas) on every model or prompt change. |
| Human review | A review queue for low-confidence fields; corrections feed the evaluation set. |

## Phase 3: Workflow automation for clients (3-4 weeks)

| Item | Detail |
|---|---|
| Configurable workflows | Per-client pipelines: for example invoice, then validate totals, then push to accounting, then notify the owner. |
| Integrations | Email inbox and Google Drive ingestion; outputs to Slack, HubSpot, QuickBooks or Xero, and Google Sheets via webhooks or n8n. |
| Scheduled reports | Weekly roll-up reports across documents, such as "contracts renewing in the next 60 days". |
| Export | Branded PDF and DOCX reports. |
| Billing | Stripe usage-based plans tied to the existing token and usage tracking. |

## Phase 4: Security and compliance (ongoing)

- Data processing agreements, regional data residency, PII redaction before LLM calls, and zero-retention provider settings.
- Audit logs for every document access and export.
- Penetration test, dependency scanning in CI, secrets in a managed vault.
- Toward SOC 2 controls if selling to larger clients.

## Rough total

About **8-12 weeks** for one senior engineer to go from this MVP to a multi-tenant, observable, client-ready product with OCR, integrations and evaluation. A two-person team could deliver Phases 1-2 in about 3-4 weeks.

## Running cost at small scale (estimate)

| Item | Monthly |
|---|---|
| API hosting (Render, Railway or Fly.io) | $7-25 |
| Postgres + storage (Supabase Pro) | $25 |
| Redis (Upstash) | $0-10 |
| LLM usage, about 10,000 documents | about $10-30 |
| Monitoring (free tiers) | $0 |
| **Total** | **about $45-90** |

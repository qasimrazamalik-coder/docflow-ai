# Architecture and Workflow

This document explains how DocFlow AI is built, which technologies it uses and why, and how a document moves through the system.

## 1. Goals

1. Turn unstructured business documents into structured data, summaries and reports without manual reading.
2. Let users ask questions and verify every answer against the source passage.
3. Keep AI spending predictable: cheap models by default, expensive ones only where they add value, hard limits per user.
4. Run end to end with no paid services and no API key, so reviewers can run it in two commands.

## 2. Components

| Component | Responsibility | Key files |
|---|---|---|
| React frontend | Login, upload, live workflow progress, report viewer, structured data, Q&A with citations, usage dashboard | `frontend/src/App.tsx`, `api.ts` |
| FastAPI backend | Auth, validation, routing, persistence, background jobs | `backend/app/main.py` |
| Ingestion | File type checks by content, text extraction per page, sentence-aware chunking | `ingestion.py` |
| Workflow engine | Ordered steps with per-step status, timing, detail and failure capture | `pipeline.py` |
| Retrieval | Hybrid search: BM25 keyword ranking plus vector similarity, merged with Reciprocal Rank Fusion; query-focused snippets | `retrieval.py` |
| AI router | Tier selection, trimming, budget enforcement, caching, schema validation, retry, fallback, usage logging | `llm.py` |
| Offline engine | Deterministic implementations of every AI task (classify, extract, summarize, insights, answer) | `local_ai.py` |
| Report renderer | Business report in Markdown from validated fields and insights | `report.py` |
| Storage | Documents, chunks with vectors, jobs, reports, usage events, Q&A history | `db.py` |

## 3. Technology choices

| Choice | Why |
|---|---|
| **FastAPI + Pydantic v2** | Typed request and response models; the same Pydantic schemas are sent to the LLM as JSON Schema and used to validate its output. |
| **SQLAlchemy Core** | One schema that runs on SQLite locally and on Postgres in production with no code changes. |
| **Vectors stored next to chunks** | No separate vector database to operate. On Postgres the embeddings are also copied to a pgvector column when the extension is available, and full-text search plus vector distance pick about 80 candidate chunks in the database; hybrid ranking then runs on those only. SQLite loads the user's chunks (fine at demo scale). |
| **Resumable workflow** | Each finished step stores its result in `jobs.state`; a worker holds a job with a lease. Locally a background task runs all steps; on Vercel (`DOCFLOW_INLINE_PIPELINE=true`) the browser calls `/api/jobs/{id}/advance`, which runs steps for up to 20 seconds per call, so large files never hit the function timeout. A crashed worker's job is picked up again when its lease expires. |
| **Hybrid retrieval** | Business documents are full of exact tokens (invoice numbers, amounts, clause names) that keyword search finds reliably and pure embeddings often miss. Vectors add tolerance for wording differences. RRF merges both without tuning score scales. |
| **OpenAI-compatible HTTP client** | Groq, Gemini, OpenRouter, Ollama and OpenAI all expose this API, so switching provider is a configuration change. No SDK dependency. |
| **Background tasks** | Uploads return immediately; the UI polls the job. Enough for an MVP; the roadmap moves this to a queue. |
| **React + Vite** | Fast builds, a static bundle that deploys to Vercel or any CDN. |

## 4. The document workflow

```mermaid
sequenceDiagram
  participant U as User
  participant A as API
  participant W as Workflow
  participant R as AI router
  participant D as Database
  U->>A: POST /api/documents (file)
  A->>A: size check, content-type check, safe name
  A->>D: document + job (7 pending steps)
  A-->>U: 201 document, job queued
  A->>W: run in background (locally) or step by step via /advance (serverless)
  W->>W: 1 extract_text (per page)
  W->>D: 2 chunk_and_index (chunks + vectors)
  W->>R: 3 extract_fields (fast tier, JSON schema)
  W->>R: 4 run_checks (fast tier extracts typed fields, Python decides pass/warn/fail)
  W->>R: 5 summarize (fast tier)
  W->>R: 6 generate_insights (smart tier, summary + fields only)
  W->>D: 7 build_report (Markdown + JSON)
  U->>A: GET /api/documents/{id} (polling)
  A-->>U: step statuses, then report id
```

Each step writes its status (`pending`, `running`, `completed`, `failed`, `skipped`), start and finish times and a one-line detail, such as `type=invoice; 5 key points; model=openai/gpt-oss-20b`. If a step fails, the job records a readable error, later steps are marked `skipped`, and the document shows as failed with a reprocess button.

## 5. Question answering

1. Load the user's chunks, optionally restricted to the selected documents.
2. Rank them with BM25 and with cosine similarity, then fuse the two rankings (RRF, k = 60).
3. Number the top passages `[1]...[n]` and send them to the model inside `<context>` tags, instructing it to cite passage numbers and to say when the answer is not in the context.
4. Factual questions go to the fast tier; analytical ones (compare, why, risk, recommend...) go to the smart tier.
5. Return the answer with citations: file, page, chunk, relevance, the most relevant part of the chunk and its best-matching sentence. In the app each `[n]` is a button that loads the full chunk from `GET /api/documents/{id}/chunks/{idx}` (owner-only) and highlights that sentence.

## 6. Data model

| Table | Contents |
|---|---|
| `documents` | owner, file name, type, size, SHA-256, characters, pages, status |
| `chunks` | document, owner, index, page, text, embedding |
| `jobs` | document, owner, status, steps (JSON), error, timestamps |
| `reports` | job, document, type, summary, structured JSON, Markdown |
| `usage_events` | owner, job, operation, tier, model, tokens in and out, cost, cache flag |
| `qa_history` | question, answer, cited sources, scope |

Every query filters by `owner`, so one user can never read another user's documents, chunks, reports or usage.

## 7. Error handling

- Upload errors return clear HTTP codes: 413 for size, 415 for type, 409 for the per-user document limit.
- Unreadable, encrypted or image-only PDFs fail their job with a message saying why.
- LLM errors (network, rate limits, 5xx) are retried with backoff; invalid JSON is retried once with a correction prompt; after that the offline engine produces the result, so the workflow still completes.
- An unexpected exception in a step is logged with a stack trace server-side, while the user sees only a short, safe message.

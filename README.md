# DocFlow AI

DocFlow turns PDFs, Word documents and text files into structured reports. Readers can ask a question and check the answer against the passages it cites.

### Which passages support an answer?

[Follow the ranking code](backend/app/retrieval.py) · [Inspect the API tests](backend/tests/test_api.py) · [Quick start](#quick-start)

`hybrid_search` combines keyword and vector rankings. A passage can rank highly without being used in the answer. The test `test_only_cited_passages_are_returned_as_sources` checks that the source list reflects that distinction.

After setup, run `cd backend && pytest -q tests/test_api.py -k "cited or do_not_answer"` from the repository root to check citation handling and the offline engine’s response when evidence is missing.

**Index maintenance.** Reprocess documents after changing embedding models. Equal vector dimensions can hide a model mismatch.

**Live demo:** https://docflow-web-rho.vercel.app. Sign in as `reviewer@docflow.ai` (the password is sent with the submission). The live site runs on Vercel with a Supabase Postgres database and Groq (`openai/gpt-oss-20b` for fast tasks, `openai/gpt-oss-120b` for insights); if Groq is unavailable it falls back to the offline engine.

Upload a PDF, DOCX or TXT file. DocFlow AI extracts its text, indexes it for search, pulls out structured business data (parties, dates, amounts, action items, risks), writes an executive summary, and produces a downloadable business report. You can then ask questions across your documents and get answers that cite the exact passages they come from. Every AI call goes through a cost-aware router that picks the cheapest suitable model, caches repeats and enforces a daily token budget.

![Report view](docs/screenshots/02-report.png)

| Ask with citations | Usage and cost |
|---|---|
| ![Ask](docs/screenshots/04-ask-with-citations.png) | ![Usage](docs/screenshots/05-usage-cost.png) |

## Features

| Capability | How it works |
|---|---|
| **Document processing** | PDF (per page), DOCX (paragraphs and tables), TXT, and scans: PNG/JPG images and scanned PDF pages are read by a vision model (OCR) when a hosted provider is active. Files are checked by content, not only by extension. |
| **AI analysis** | Structured extraction validated against a Pydantic schema, an executive summary, and recommendations with open questions. |
| **RAG with sources** | Answers stream in as the model writes them, and follow-up questions keep the conversation's context. Hybrid retrieval (BM25 keyword scoring + vector similarity, merged with Reciprocal Rank Fusion). Answers cite numbered passages with file name, page, chunk and a highlighted snippet. Each `[n]` in an answer is clickable and opens the full source passage with the cited sentence highlighted, with previous and next passages one click away. Questions can be scoped to selected documents. On Postgres the database picks candidate passages (full-text search plus pgvector when available) instead of loading every chunk. Offline answers say so when the documents do not cover a question. Measured with a retrieval evaluation (see below). |
| **Workflow automation** | A seven-step pipeline (extract, index, extract fields, run checks, summarize, insights, report). Each step's status, model, tokens and cost is stored and shown live in the UI. The workflow is resumable: on serverless hosts the browser runs it step by step, so large files never hit a request timeout. |
| **Automatic checks** | For invoices, contracts and meeting notes the model extracts typed fields, and plain Python checks them: line items add up to the subtotal, tax and total maths, due dates; contract term, auto-renewal notice deadline, termination fee, governing law, signatories; action items without an owner or due date. Results are Pass, Warning or Fail, shown at the top of the report and in the PDF. The model only reads the values; it never decides a result, and a file that tries to instruct the AI gets an extra warning. |
| **Business reports** | Report with summary, key points, parties, dates, amounts, action items, risks and recommendations. Download as PDF, Word (`.docx`), `.md` or `.json`. |
| **Document comparison** | Compare two documents (two contract versions, a quote and its invoice): a table of differences rated by impact, with a summary and recommendations. |
| **Cost-aware AI** | Task-based model tiers, input trimming, a result cache in the database (shared by all server instances), a per-user daily token budget with automatic downgrade, JSON validation with one retry, and an offline fallback. A usage page shows calls, tokens, cache hits and estimated cost, including tokens spent on attempts that failed and fell back. See [docs/COST_STRATEGY.md](docs/COST_STRATEGY.md). |
| **Processing history** | Every document, job, report and question is stored per user. Reprocess or delete documents from the UI. |
| **Security** | JWT auth, per-user data isolation, rate limits shared across instances (stricter for uploads and questions), upload size and type checks, a prompt-injection guard that also flags poisoned files in the report, personal data (emails, phones, IBANs, card numbers) redacted before it reaches a hosted model, secrets only from environment variables. See [SECURITY.md](SECURITY.md). |
| **Works with no API key** | The default `local` provider runs every AI task with a deterministic offline engine, so the whole app runs and the tests pass with zero cost and no network. Add a free Groq or Gemini key for LLM quality. |

## Tech stack

- **Frontend:** React 18, TypeScript, Vite. Markdown rendering is sanitized with DOMPurify.
- **Backend:** Python, FastAPI, Pydantic v2, SQLAlchemy Core.
- **Storage:** SQLite by default; Postgres (for example Supabase) through `DOCFLOW_DATABASE_URL=postgresql+psycopg://...`. CI runs the full test suite on Postgres 16 too.
- **Embeddings:** a hashed bag-of-words model by default (no download); set `DOCFLOW_EMBEDDER=fastembed` for neural `BAAI/bge-small-en-v1.5` embeddings (`pip install -r requirements-fastembed.txt`).
- **AI:** any OpenAI-compatible endpoint (Groq, Gemini, OpenRouter, Ollama, OpenAI) through a small `httpx` client, with no vendor SDK lock-in.
- **Ops:** Docker, Docker Compose, GitHub Actions CI, Vercel (API as a Python function, frontend as a static site) with Supabase Postgres; a Render blueprint and a Hugging Face Spaces script are kept as alternatives.

## Quick start

Requirements: Python 3.11+ and Node 20+.

```bash
# 1. Backend
cd backend
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
cp .env.example .env               # works as-is in offline mode
uvicorn app.main:app --reload --port 8000

# 2. Frontend (new terminal)
cd frontend
npm install
npm run dev
```

Open http://localhost:5173 and sign in with the demo account (pre-filled): `demo@docflow.ai` / `demo12345`.
Then upload the files in [`samples/`](samples): a two-page invoice PDF, an invoice whose line items do not add up (`acme-invoice-error.pdf`, to see a failed check), a services agreement DOCX and meeting notes TXT, all fictional.

API docs (Swagger) are at http://localhost:8000/docs.

**With Docker:** `docker compose up --build`, then open http://localhost:5173.

### Use a real LLM (free)

1. Get a free key from [Groq](https://console.groq.com/keys) or [Google AI Studio](https://aistudio.google.com/apikey).
2. Sign in as an admin and open **AI settings**. Pick a provider from the menu (Offline engine, Groq, Google Gemini, OpenRouter, OpenAI, Ollama or any other OpenAI-compatible API), paste the key, click **Test connection & load models**, choose the fast and smart models, then **Save**. The change applies at once, with no restart. Keys are encrypted at rest with a key derived from `DOCFLOW_JWT_SECRET` and are never sent back to the browser (only the last four characters are shown). In production only the emails listed in `DOCFLOW_LLM_SETTINGS_EDITORS` can change these settings; other admins, such as a shared demo account, see them read-only.
3. Alternatively, set `DOCFLOW_LLM_PROVIDER=openai_compatible` and `DOCFLOW_LLM_API_KEY=...` in `backend/.env` and restart. Settings saved in the page override these variables.

## Architecture

```mermaid
flowchart LR
  UI[React app] -->|JWT| API[FastAPI]
  API --> Q[Background job]
  Q --> S1[Extract text] --> S2[Chunk and index] --> S3[Extract fields] --> S4[Summarize] --> S5[Insights] --> S6[Build report]
  S3 & S4 & S5 --> R{AI router}
  API -->|/api/qa| H[Hybrid search: BM25 + vectors, RRF] --> R
  R -->|fast tier| F[Small model]
  R -->|smart tier| M[Large model]
  R -->|no key / budget spent / error| L[Offline engine]
  R --> C[(Cache)]
  R --> U[(Usage log)]
  API --> DB[(SQLite or Postgres)]
```

Full write-up: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## API overview

| Method | Path | Purpose |
|---|---|---|
| POST | `/api/auth/login` | Get a JWT |
| POST | `/api/documents` | Upload a file and queue the workflow |
| GET | `/api/documents` | Processing history |
| GET | `/api/documents/{id}` | Document with live job status |
| POST | `/api/documents/{id}/reprocess` | Run the workflow again |
| GET | `/api/documents/{id}/chunks/{idx}` | One indexed passage (the source behind a citation), with its neighbours |
| DELETE | `/api/documents/{id}` | Delete a document, its chunks and report |
| GET | `/api/jobs`, `/api/jobs/{id}` | Workflow runs and step status |
| POST | `/api/jobs/{id}/advance` | Run the next steps (serverless mode; the browser calls it) |
| GET | `/api/reports/{id}` | Report with structured data |
| GET | `/api/reports/{id}/download?format=pdf\|docx\|md\|json` | Download the report |
| POST | `/api/qa` | Ask a question, optionally scoped to `document_ids`; pass `thread_id` and `history` for follow-ups |
| POST | `/api/qa/stream` | The same answer as server-sent events, streamed as it is written |
| POST | `/api/compare` | Compare two processed documents |
| GET | `/api/qa/history` | Past questions and answers |
| GET | `/api/usage` | Tokens, cost, cache hits, budget and routing policy |

## Tests

```bash
cd backend && pytest -q
```

135 backend tests (one runs only on Postgres) cover the full pipeline for all file types, the automatic checks for invoices, contracts and meeting notes (maths, dates, missing owners, signatories and boundary values), cited Q&A (only the passages an answer cites are returned, each with its cited sentence), the owner-only passage endpoint behind clickable citations, streaming answers, follow-up threads, comparison, scoping, caching, per-user isolation, file validation, graceful failure on broken files, report downloads (PDF, Word, Markdown, JSON), retrieval quality, offline answers that refuse unrelated questions, the usage endpoint, deletion, upload and question rate limits, the step-by-step (serverless) workflow and the upload size limit. The router tests use a fake provider to check tier selection, JSON validation and retry, retry of empty replies and of Groq's `json_validate_failed`, text normalisation, fallback on provider errors, cost recorded for failed attempts, budget exhaustion, the shared cache, input trimming, personal-data redaction and restoration (also inside a stream), and OCR through the vision model. Prompt-injection tests check that a file cannot close its `<document>` tag and that a poisoned file is flagged in its report. The settings tests check admin-only access, key encryption, that keys are never returned, URL validation (private and internal addresses are refused in production), the editor allowlist, and switching providers at runtime without breaking calls in flight.

CI runs the backend tests on SQLite, on Postgres with pgvector and on plain Postgres, the frontend build, and Playwright end-to-end tests (sign in, upload, report, Word download, cited Q&A with a follow-up, a citation that opens its source passage, compare, no horizontal overflow and no console errors) at 375 px and 1440 px:

```bash
cd frontend && npx playwright install chromium && E2E_PYTHON=../backend/.venv/bin/python npm run e2e
```

### Answer-quality evaluation

`evals/golden.json` lists facts the reports and answers must contain for the three samples (amounts, dates, parties, action items, who does what by when, and a question the documents cannot answer). A test runs it with the offline engine; run it against a server with a real model before and after changing a prompt:

```bash
python scripts/run_evals.py                                    # offline engine, in-process
python scripts/run_evals.py --url http://localhost:8000 --password <demo password>   # whatever provider the server uses
```

Current scores: offline engine 24/25, Groq (`gpt-oss-20b` / `gpt-oss-120b`) 25/25.

### Retrieval evaluation

`scripts/eval_rag.py` asks 16 questions over the three samples (indexed together, so retrieval must also pick the right document) and checks whether the chunk holding the expected passage comes back.

| Embedder | Chunk size | hit@3 | MRR |
|---|---|---|---|
| hashed (default) | 1000 | 1.00 | 0.969 |
| hashed (default) | 300 | 1.00 | 0.927 |
| fastembed `bge-small-en-v1.5` | 1000 | 1.00 | 0.969 |
| fastembed `bge-small-en-v1.5` | 300 | 1.00 | 0.969 |

```bash
python scripts/eval_rag.py --chunk-size 300 --overlap 50 [--embedder fastembed]
```

The sample set is small, so treat these as a regression check rather than a benchmark. A test keeps hit@3 ≥ 0.9 and MRR ≥ 0.8.

## Project structure

```
backend/
  app/
    main.py        API routes
    pipeline.py    workflow steps and job tracking
    llm.py         cost-aware AI router and OpenAI-compatible client
    local_ai.py    offline engine for every AI task
    retrieval.py   hybrid BM25 + vector search and snippets
    ingestion.py   file validation, text extraction, chunking
    report.py      Markdown and PDF report renderers
    schemas.py     Pydantic contracts and structured-output schemas
    security.py    JWT auth and rate limiting
    db.py          database schema
    config.py      settings from environment variables
  tests/
frontend/src/      React app (App.tsx, api.ts, styles.css)
samples/           fictional demo documents
scripts/           sample generator, retrieval evaluation
docs/              architecture, cost strategy, challenges, roadmap, screenshots
```

## Documentation

- [Architecture and workflow](docs/ARCHITECTURE.md)
- [Cost-aware AI strategy](docs/COST_STRATEGY.md)
- [Challenges and solutions](docs/CHALLENGES.md)
- [Production roadmap and estimate](docs/PRODUCTION_ROADMAP.md)
- [Deployment guide](docs/DEPLOYMENT.md)
- [Security and guardrails](SECURITY.md)
- [Contributing guidelines](CONTRIBUTING.md)

## Limitations

- OCR needs a hosted provider with a vision model (Groq and Gemini have one); the offline engine cannot read scans.
- The offline engine is extractive: it selects sentences rather than writing new text. Connect an LLM for fluent summaries.
- pgvector search scans the user's chunks without an approximate index (vector sizes differ between embedders). Add an HNSW index for a fixed embedder at large scale.
- Demo accounts come from an environment variable; production should use a real identity provider.

## Author

**Qasim Raza Malik**, AI and backend engineer. [GitHub](https://github.com/qasimrazamalik-coder) · [LinkedIn](https://linkedin.com/in/qasim-raza-malik)

Licensed under the [MIT License](LICENSE).

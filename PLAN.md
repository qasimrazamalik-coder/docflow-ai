# PLAN.md: remaining work

Status: the MVP is built and tested offline (59 tests passing, frontend builds, UI checked at desktop and mobile widths). The phases below need your machine, your accounts or a real API key. Do them in order, one per Claude Code session.

## Phase 1: Local run and GitHub (about 30 min)
- [x] Unzip into a folder, `git init`, first commit.
- [x] Backend: venv, `pip install -r requirements-dev.txt`, `pytest -q` passes.
- [x] Frontend: `npm install`, `npm run build` passes, `npm run dev` works with the backend.
- [x] Create the GitHub repo `docflow-ai` (public, for the assignment) and push `main`.
- [x] Check that CI is green on GitHub Actions.

## Phase 2: Real LLM (about 1-2 h)
- [x] Add a free Groq key (saved encrypted through the AI settings page; works the same as `backend/.env`). Groq retired the Llama defaults, so the defaults are now `openai/gpt-oss-20b` (fast) and `openai/gpt-oss-120b` (smart).
- [x] Process the three samples. Read each report: are fields correct, is the summary fluent, are citations right?
- [x] Fix prompt or schema issues in `pipeline.py` and `main.py` (the answer prompt). Keep the tests offline. Fixed: output cap raised to 2048 (gpt-oss reasoning used most of 900, so JSON was cut off and extraction fell back to the offline engine); every schema field is now required in the prompt; Groq `json_validate_failed` and empty replies are retried; key points, action items, risks, title and dates are spelled out in the extract prompt; model typography (non-breaking hyphens, `【1】` citations) is normalised; Q&A returns only the passages the answer cites.
- [x] Ask 5 questions in the UI, including one not answerable from the documents; it must say so.
- [x] Check the Usage page shows real tokens, cost and a cache hit.

## Phase 3: Deploy (about 1 h)
- [x] API on Vercel (project `docflow-api`, root `backend`, region `arn1`) with Supabase Postgres. New demo passwords and `DOCFLOW_LLM_SETTINGS_EDITORS` set as Vercel secrets. See `docs/DEPLOYMENT.md`. (Hugging Face Docker Spaces need PRO; Render needs a card.)
- [x] Frontend on Vercel (project `docflow-web`, root `frontend`); `/api` is proxied to the API project, so no CORS setup.
- [x] Smoke test the live site: login, upload, report, PDF download, Q&A, usage.
- [x] Add the live demo link and demo login to the README.

## Phase 4: Strong extras (optional, 0.5-1 day)
- [x] Neural embeddings: add a `FastEmbedEmbedder` (bge-small) behind the `Embedder` protocol in `retrieval.py`, selected by env var; keep `HashedEmbedder` as the default for tests.
- [x] Retrieval evaluation: `scripts/eval_rag.py` with about 15 question/expected-passage pairs over `samples/`; report hit@3 and MRR in the README.
- [x] Supabase Postgres via `DOCFLOW_DATABASE_URL` (add `psycopg[binary]` to requirements).
- [x] PDF export of reports.

## Phase 4b: Upgrades after the first live demo
- [x] Cost: tokens spent on failed attempts are recorded; each workflow step shows model, tokens and cost.
- [x] AI result cache and rate limits moved to the database (shared by serverless instances); stricter upload and question limits.
- [x] Prompt-injection hardening (tag fencing, poisoned files flagged in the report) and personal-data redaction before hosted models.
- [x] Resumable, browser-driven workflow for serverless hosting; Postgres candidate search with full-text and pgvector.
- [x] OCR for scanned PDFs and images (vision model), document comparison, Word export, follow-up questions, streamed answers.
- [x] Golden-fact eval set (`evals/golden.json`, `scripts/run_evals.py`) and Playwright end-to-end tests at 375 px and 1440 px in CI.
- [ ] Preview deployments of the API: `DOCFLOW_DEMO_USERS` for the Preview target must be re-entered in Vercel (sensitive values cannot be copied).

## Phase 5: Submission (about 1 h)
- [ ] Record a 2-minute demo video: upload, live steps, report, structured data, cited Q&A, usage page.
- [x] Final review: run a security review skill or agent, `pytest -q`, `npm run build`.
- [ ] Reply to Smart AI Marketing Lab with the repo link, live demo, video and docs links.

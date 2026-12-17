# PLAN.md: remaining work

Status: the MVP is built and tested offline (51 tests passing, frontend builds, UI checked at desktop and mobile widths). The phases below need your machine, your accounts or a real API key. Do them in order, one per Claude Code session.

## Phase 1: Local run and GitHub (about 30 min)
- [x] Unzip into a folder, `git init`, first commit.
- [x] Backend: venv, `pip install -r requirements-dev.txt`, `pytest -q` passes.
- [x] Frontend: `npm install`, `npm run build` passes, `npm run dev` works with the backend.
- [x] Create the GitHub repo `docflow-ai` (public, for the assignment) and push `main`.
- [x] Check that CI is green on GitHub Actions.

## Phase 2: Real LLM (about 1-2 h)
- [ ] Add a free Groq key to `backend/.env` (`DOCFLOW_LLM_PROVIDER=openai_compatible`).
- [ ] Process the three samples. Read each report: are fields correct, is the summary fluent, are citations right?
- [ ] Fix prompt or schema issues in `pipeline.py` and `main.py` (the answer prompt). Keep the tests offline.
- [ ] Ask 5 questions in the UI, including one not answerable from the documents; it must say so.
- [ ] Check the Usage page shows real tokens, cost and a cache hit.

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

## Phase 5: Submission (about 1 h)
- [ ] Record a 2-minute demo video: upload, live steps, report, structured data, cited Q&A, usage page.
- [x] Final review: run a security review skill or agent, `pytest -q`, `npm run build`.
- [ ] Reply to Smart AI Marketing Lab with the repo link, live demo, video and docs links.

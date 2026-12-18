# CLAUDE.md: DocFlow AI

Working notes for Claude Code. Keep this file short; details live in `docs/`.

## What this is
Assignment MVP for Smart AI Marketing Lab: upload PDF/DOCX/TXT, extract text and structured fields, hybrid RAG with citations, a seven-step report workflow with automatic checks, cost-aware LLM routing, processing history. FastAPI backend + React/Vite frontend.

## Commands
- Backend: `cd backend && pip install -r requirements-dev.txt && uvicorn app.main:app --reload --port 8000`
- Tests: `cd backend && pytest -q` (all must pass, 109 on SQLite plus 1 Postgres-only; they run offline)
- E2E: `cd frontend && npx playwright install chromium && E2E_PYTHON=../backend/.venv/bin/python npm run e2e`
- Evals: `python scripts/run_evals.py` (offline) or `--url http://localhost:8000` for a live provider
- Frontend: `cd frontend && npm install && npm run dev` (proxies /api to :8000)
- Build check: `cd frontend && npm run build`
- Samples: `python scripts/make_samples.py` (needs reportlab)

## Layout
`backend/app/`: main.py (routes), pipeline.py (workflow), llm.py (AI router), local_ai.py (offline engine), retrieval.py (BM25 + vectors + RRF), ingestion.py, llm_settings.py (admin provider menu, encrypted keys), checks.py (typed fields + pass/warn/fail checks), report.py, schemas.py, security.py, db.py, config.py.
`frontend/src/`: App.tsx (all views), api.ts (typed client), styles.css.

## Rules
- Every AI call goes through `AIRouter.run(...)` with a `local_fn` fallback and, for structured output, a Pydantic `schema=`.
- Every query on user data filters by `owner`.
- Settings come only from `DOCFLOW_*` env vars (`config.py`). Never hard-code or commit keys; `.env` is git-ignored.
- Tests must not call real providers. Use the `local` provider or `FakeRemote` in `tests/test_router.py`.
- Keep the offline mode working: the app must run with no API key.
- Before saying a change is done: run `pytest -q` and `npm run build`, and for UI changes look at the page.

## Token efficiency
- Read only the files a task touches; this file and PLAN.md describe the rest.
- Use subagents for broad searches and long test or build output; keep the main thread for decisions.
- One phase of PLAN.md per session; `/clear` between phases.

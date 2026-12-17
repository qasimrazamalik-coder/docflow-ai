# Security and Guardrails

## Reporting a vulnerability

Please email **iamqasimrazamalik@gmail.com** with details and steps to reproduce. Do not open a public issue for security problems.

## Guardrails in the code

| Area | Guardrail | Where |
|---|---|---|
| Secrets | All keys and secrets come from environment variables. `.env` is git-ignored; only `.env.example` is committed. The API refuses to start in production with the default JWT secret. | `config.py`, `.gitignore` |
| Authentication | JWT (HS256) with expiry; passwords compared in constant time against salted PBKDF2 hashes. | `security.py` |
| Authorisation | Every database query filters by the signed-in user, so documents, chunks, reports, Q&A and usage are isolated per user. Tested. | `main.py`, `tests/test_api.py` |
| Rate limiting | Per-user, per-route limit (30/min) and per-IP login limit (10/min). | `security.py` |
| Uploads | Size limit enforced while reading; extension allowlist; content checks (PDF header, DOCX structure, no binary TXT); generated storage names; encrypted PDFs rejected; per-user document cap. | `ingestion.py`, `main.py` |
| Prompt injection | Document text is wrapped in `<document>` or `<context>` tags, and the system prompt marks it as untrusted data whose instructions must be ignored. | `llm.py` |
| Output safety | LLM output is validated against Pydantic schemas before storage. Markdown is sanitised with DOMPurify before rendering. | `llm.py`, `App.tsx` |
| Cost abuse | Per-user daily token budget, input and output token caps, caching. | `llm.py` |
| HTTP | Strict CORS allowlist, `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`; generic 500 messages with no stack traces sent to clients. | `main.py` |
| Containers | API runs as a non-root user. | `backend/Dockerfile` |

## Known limits of the MVP

- Demo users are configured by environment variable. Use a real identity provider in production.
- The rate limiter, cache and budgets are in memory per process. Use Redis when running several instances.
- Uploaded files are stored on local disk unencrypted. Use encrypted object storage in production.
- The JWT is kept in `localStorage`. For production, prefer HttpOnly cookies with CSRF protection.

## Before any public demo

1. Set `DOCFLOW_ENVIRONMENT=production` and a strong `DOCFLOW_JWT_SECRET`.
2. Change the demo passwords in `DOCFLOW_DEMO_USERS`.
3. Restrict `DOCFLOW_CORS_ORIGINS` to the real frontend URL.
4. Never upload real client documents to a demo instance.

# Deployment Guide

The recommended free setup is the API on **Render** and the frontend on **Vercel**. Any Docker host works for the API.

## 1. API on Render (free plan)

1. Push the repository to GitHub.
2. In Render: **New > Blueprint**, pick the repository. Render reads `render.yaml`.
3. Set the secret values when prompted:
   - `DOCFLOW_LLM_API_KEY`: your Groq key, or leave the provider as `local` for offline mode.
   - `DOCFLOW_DEMO_USERS`: for example `reviewer@company.com:<a strong password>:admin`.
   - `DOCFLOW_CORS_ORIGINS`: your Vercel URL, for example `https://docflow-ai.vercel.app`.
   - `DOCFLOW_DATABASE_URL`: optional Supabase Postgres URL. Without it, SQLite is used and **data resets when the free instance restarts**, which is fine for a demo.
4. Check `https://<service>.onrender.com/api/health`.

Free Render instances sleep when idle; the first request can take about 30-60 seconds.

## 2. Frontend on Vercel

1. In Vercel: **Add New > Project**, import the repository, set the **root directory** to `frontend`.
2. Add the environment variable `VITE_API_URL=https://<service>.onrender.com`.
3. Deploy. `frontend/vercel.json` handles the build and SPA routing.
4. Add the Vercel URL to `DOCFLOW_CORS_ORIGINS` on Render if you have not already.

## 3. Docker anywhere

```bash
cp backend/.env.example backend/.env   # edit values
docker compose up --build
```

## Production checklist

- [ ] `DOCFLOW_ENVIRONMENT=production` (the API refuses to start with the default JWT secret)
- [ ] Strong, unique `DOCFLOW_JWT_SECRET`
- [ ] Demo passwords changed
- [ ] `DOCFLOW_CORS_ORIGINS` set to the exact frontend URL
- [ ] API key stored only in the host's secret settings, never in Git
- [ ] Health check passing
